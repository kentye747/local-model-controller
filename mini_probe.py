"""Read-only mini DSH/Hermes metadata probe. No prompts, credentials or inference."""
import datetime
import contextlib
import hashlib
import json
import pathlib
import re
import socket
import os
import stat
import sqlite3
import shlex
import math
import subprocess
import time
import urllib.request
import urllib.parse

SAFE_ID = re.compile(r'[A-Za-z0-9_-]{1,180}\Z')

def run(args, timeout=.6):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                       env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LC_ALL':'C'})
    return p.stdout if p.returncode == 0 else ''

# Darwin libproc, using the 64-bit layouts in sys/proc_info.h. Reject unknown
# layouts rather than applying offsets to a different ABI. The probe only
# reads process metadata and loopback endpoints, never connection payloads.
class DarwinConnections:
    SSH = {'/usr/libexec/sshd-session', '/usr/sbin/sshd'}
    DSH = '/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness'

    def __init__(self, ports):
        import ctypes as c
        self.lib = c.CDLL('/usr/lib/libproc.dylib', use_errno=True)
        self.listeners = {}
        self.links = set()
        self.paths = {}
        ids = (c.c_int * 16384)()
        count = self.lib.proc_listpids(4, os.getuid(), ids, c.sizeof(ids))  # PROC_UID_ONLY
        if not 0 < count < c.sizeof(ids) or count % 4:
            raise OSError('Process list unavailable')
        for pid in ids[:count//4]:
            if pid <= 0: continue
            path = self.executable(pid)
            if not path: continue
            if (path not in self.SSH and path != self.DSH and
                    not pathlib.Path(path).name.lower().startswith('python') and
                    not path.startswith(('/Applications/Hermes.app/', str(pathlib.Path.home()/'.hermes/tools')+'/'))):
                continue
            self.paths[pid] = path
            for fd in self.descriptors(pid, 2):  # PROX_FDTYPE_SOCKET
                buf = c.create_string_buffer(4096)
                size = self.lib.proc_pidfdinfo(pid, fd, 3, buf, len(buf))
                if size <= 0: continue  # descriptor closed during enumeration
                row = self.endpoint(buf.raw[:size])
                if not row: continue
                local, peer, state = row
                if state == 1 and local in ports:
                    self.listeners.setdefault(local, set()).add(pid)
                elif state == 4 and (peer in ports or local in ports):
                    self.links.add((pid, local, peer))

    def executable(self, pid):
        import ctypes as c
        buf = c.create_string_buffer(4096)
        if self.lib.proc_pidpath(pid, buf, len(buf)) <= 0: return ''
        return os.fsdecode(buf.value)

    def descriptors(self, pid, kind):
        import ctypes as c, struct
        buf = c.create_string_buffer(8 * 16384)
        size = self.lib.proc_pidinfo(pid, 1, 0, buf, len(buf))  # PROC_PIDLISTFDS
        if size <= 0: return []
        if size >= len(buf) or size % 8: raise OSError('Incomplete descriptor list')
        return [fd for fd, typ in struct.iter_unpack('=iI', buf.raw[:size]) if typ == kind]

    @staticmethod
    def endpoint(raw):
        import struct
        if len(raw) != 792: raise OSError('Unknown socket layout')
        if struct.unpack_from('=i', raw, 256)[0] != 2: return None  # SOCKINFO_TCP
        family = struct.unpack_from('=i', raw, 184)[0]
        if family not in (socket.AF_INET, socket.AF_INET6): return None
        state = struct.unpack_from('=i', raw, 344)[0]
        if state not in (1, 4): return None
        loop = socket.inet_pton(family, '127.0.0.1' if family == socket.AF_INET else '::1')
        if raw[328-len(loop):328] != loop or (state == 4 and raw[312-len(loop):312] != loop):
            return None
        return struct.unpack_from('!H', raw, 268)[0], struct.unpack_from('!H', raw, 264)[0], state

    def has_forward(self, port):
        owners = self.listeners.get(port, set())
        if len(owners) != 1: return False
        pid = next(iter(owners))
        return self.paths.get(pid) in self.SSH and self.executable(pid) == self.paths[pid]

    def clients(self, port, ssh=True):
        owners = self.listeners.get(port, set())
        if len(owners) != 1: return set()
        owner = next(iter(owners))
        if ssh and self.paths.get(owner) not in self.SSH: return set()
        if self.executable(owner) != self.paths.get(owner): return set()
        # A client-side socket alone cannot prove which process accepted it.
        return {pid for pid, local, peer in self.links
                if peer == port and pid != owner and (owner, port, local) in self.links
                and self.executable(pid) == self.paths.get(pid)}

    def lock_owner(self, path, candidates):
        import ctypes as c, struct
        try: info = path.lstat()
        except FileNotFoundError: return None
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid(): return None
        matches = set()
        for pid in candidates:
            if self.paths.get(pid) != self.DSH or self.executable(pid) != self.DSH: continue
            for fd in self.descriptors(pid, 1):  # PROX_FDTYPE_VNODE
                buf = c.create_string_buffer(512)
                size = self.lib.proc_pidfdinfo(pid, fd, 1, buf, len(buf))
                if size <= 0: continue
                if size != 176: raise OSError('Unknown vnode layout')
                if (struct.unpack_from('=I', buf, 24)[0] == info.st_dev and
                        struct.unpack_from('=Q', buf, 32)[0] == info.st_ino):
                    matches.add(pid)
                    break
        return next(iter(matches)) if len(matches) == 1 else None


def hermes_process(home, pid):
    """Prove a local Hermes owner without returning argv or credentials."""
    if type(pid) is not int or pid<=0:return None
    exe=run(['/bin/ps','-p',str(pid),'-o','comm=']).strip()
    roots=(str(home/'.hermes/tools')+'/', '/Applications/Hermes.app/')
    if not any(exe.startswith(root) for root in roots):return None
    args=shlex.split(run(['/bin/ps','-p',str(pid),'-o','args=']))
    if not any('hermes_cli.main' in arg for arg in args):return None
    stamp=run(['/bin/ps','-p',str(pid),'-o','lstart=']).strip()
    return datetime.datetime.strptime(stamp,'%a %b %d %H:%M:%S %Y').timestamp()

def idle_gateway_pid(home):
    """A live native reply can distinguish an idle keep-alive from active work."""
    path=home/'.hermes/gateway.sock'
    try:
        info=path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid():return None
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as channel:
            channel.settimeout(.5);channel.connect(str(path))
            channel.sendall(b'{"protocol":1,"verb":"active-work","id":"controller-idle","params":{}}\n')
            data=b''
            while b'\n' not in data and len(data)<65536:
                chunk=channel.recv(8192)
                if not chunk:return None
                data+=chunk
        reply=json.loads(data.split(b'\n',1)[0]);result=reply.get('result') or {}
        if (reply.get('ok') is True and reply.get('protocol')==1 and reply.get('id')=='controller-idle'
                and type(result.get('active_agents')) is int and result['active_agents']==0
                and result.get('active_work')==[] and type(result.get('pid')) is int):
            return result['pid']
    except (OSError,ValueError,TypeError,AttributeError):pass
    return None

def native_lease_rows(home, ports, now, process_reader, connection_reader,idle_reader=None):
    """Read only native ownership and session identity, never messages or prompts."""
    root=home/'.hermes'
    databases=[('default',root/'state.db')]
    # Multiplexed gateways keep each named profile's leases in its own DB.
    # Only inspect real immediate profile directories inside this Hermes home.
    profiles=root/'profiles'
    if profiles.exists():
        for folder in sorted(profiles.iterdir()):
            if (SAFE_ID.fullmatch(folder.name) and folder.is_dir() and not folder.is_symlink()
                    and not (folder/'state.db').is_symlink()):
                databases.append((folder.name,folder/'state.db'))
    sessions=[];clients=[];matched=set();identities={};connections={}
    def identity(pid):
        if pid not in identities:identities[pid]=process_reader(home,pid)
        return identities[pid]
    def connected(port):
        if port not in connections:connections[port]=connection_reader(port)
        return connections[port]
    errors=[]
    for profile,db in databases:
        if db.is_symlink() or not db.is_file():continue
        try:
            with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=.15)) as conn:
                conn.row_factory=sqlite3.Row
                leases=conn.execute('SELECT conversation_id,holder,acquired_at,expires_at FROM session_turn_leases WHERE expires_at>? LIMIT 64',(now,)).fetchall()
                for lease in leases:
                    match=re.search(r'(?:^|:)pid=(\d+)(?::|$)',str(lease['holder'] or ''))
                    if not match:continue
                    pid=int(match[1]);acquired=float(lease['acquired_at']);expires=float(lease['expires_at'])
                    if not all(math.isfinite(x) for x in (acquired,expires)) or not acquired<=now+2 or expires<=now:continue
                    if pid<=0:continue
                    born=identity(pid)
                    if born is None or born>acquired:continue
                    # The lease's canonical conversation is the authority; never pick the
                    # latest session by timestamp or read a different conversation's title.
                    rows=conn.execute('SELECT id,title,model,billing_base_url FROM sessions WHERE id=? AND ended_at IS NULL',
                                      (lease['conversation_id'],)).fetchall()
                    for row in rows:
                        url=urllib.parse.urlsplit(row['billing_base_url'] or '')
                        if (url.scheme!='http' or url.hostname not in ('127.0.0.1','localhost','::1')
                                or url.path.rstrip('/')!='/v1' or url.port not in ports):continue
                        if pid not in connected(url.port):continue
                        sessions.append({'agent':'Hermes','session_id':row['id'],
                            'title':' '.join(str(row['title'] or 'Hermes 活动会话').split())[:160],
                            'model_id':row['model'],'base_url':'http://127.0.0.1:'+str(url.port)+'/v1',
                            'owner_pid':pid,'process_started_at':born,'lease_acquired_at':acquired,
                            'lease_expires_at':expires,'request_connected':True,
                            'phase':'模型请求中','provenance':'Hermes 原生会话处理租约','profile':profile})
                        matched.add((pid,url.port))
        except (OSError,ValueError,TypeError,sqlite3.Error) as exc:
            errors.append(exc)
    # Preserve a proven caller even when the native session lease is unavailable.
    # Its task stays explicitly unknown rather than borrowing a nearby title.
    idle=None;idle_checked=False
    for port in ports:
        for pid in connected(port):
            if (pid,port) in matched or identity(pid) is None:continue
            if idle_reader is not None and not idle_checked:
                idle=idle_reader();idle_checked=True
            if pid==idle:continue
            clients.append({'agent':'Hermes','owner_pid':pid,'port':port,
                            'request_connected':True})
    if errors and not sessions and not clients:raise errors[0]
    return sessions,clients

def snapshot(home=None,direct_ports=None):
    home=home or pathlib.Path.home()
    result={'schema':1,'host':socket.gethostname(),'generated_at':time.time(),'sessions':[],
            'gateway':{},'note':''}
    result.update(direct_sessions=[],direct_clients=[],direct_note='')
    ports=set(direct_ports if direct_ports is not None else (18434,18080))
    try:
        net=DarwinConnections(ports)
        if not any(net.has_forward(port) for port in ports):
            raise OSError('No verified forward')
        rows,clients=native_lease_rows(home,ports,time.time(),hermes_process,net.clients,
                                      idle_reader=lambda:idle_gateway_pid(home))
        result.update(direct_sessions=rows,direct_clients=clients)
    except (OSError,ValueError,KeyError,TypeError,AttributeError,sqlite3.Error,subprocess.TimeoutExpired):
        result['direct_note']='mini Hermes 会话租约暂不可读'
    result['generated_at']=time.time()
    return result

if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--direct-ports',default='18434,18080')
    args=parser.parse_args();ports={int(x) for x in args.direct_ports.split(',') if x}
    if len(ports)>16 or any(p<1 or p>65535 for p in ports):parser.error('invalid direct ports')
    print(json.dumps(snapshot(direct_ports=ports),ensure_ascii=False))
