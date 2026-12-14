import test_support
import pathlib
import socket
import struct
import sys
import unittest
from unittest.mock import patch
import mini_probe as p
import remote_activity as r
import activity
from test_remote_activity import sample, models, route


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.net=object.__new__(p.DarwinConnections)
        self.net.paths={8:'/usr/libexec/sshd-session',9:'/opt/python'}
        self.net.listeners={18434:{8}}
        self.net.links={(8,18434,59000),(9,59000,18434)}
        self.net.executable=self.net.paths.get

    def test_exact_socket_pair_required(self):
        self.assertEqual(self.net.clients(18434),{9})
        self.net.links.remove((8,18434,59000))
        self.assertEqual(self.net.clients(18434),set())

    def test_fake_or_ambiguous_listener_refused(self):
        self.net.paths[8]='/tmp/sshd-session'
        self.assertFalse(self.net.has_forward(18434))
        self.assertFalse(self.net.clients(18434))
        self.net.paths[8]='/usr/sbin/sshd'
        self.net.listeners[18434].add(10)
        self.assertFalse(self.net.clients(18434))

    def test_direct_session_without_model_id_never_borrows_one(self):
        data=sample()
        data['direct_sessions'][0]['model_id']=''
        self.assertEqual(r.direct_rows(data,models(),[route()],101),[])

    def test_process_changed_during_read(self):
        self.net.executable=lambda pid:'/opt/other' if pid==9 else self.net.paths.get(pid)
        self.assertFalse(self.net.clients(18434))

    def test_socket_layout_and_state(self):
        data=bytearray(792)
        for offset,value in [(184,socket.AF_INET),(256,2),(344,4)]:
            struct.pack_into('=i',data,offset,value)
        data[308:312]=data[324:328]=socket.inet_aton('127.0.0.1')
        struct.pack_into('!H',data,264,18434)
        struct.pack_into('!H',data,268,59000)
        self.assertEqual(self.net.endpoint(data),(59000,18434,4))
        self.assertRaises(OSError,self.net.endpoint,data[:-1])
        data[308:312]=socket.inet_aton('203.0.113.2')
        self.assertIsNone(self.net.endpoint(data))
        struct.pack_into('=i',data,344,6)
        self.assertIsNone(self.net.endpoint(data))

    @unittest.skipUnless(sys.platform=='darwin','macOS kernel metadata')
    def test_real_loopback_and_close(self):
        import os
        with socket.socket() as server:
            server.bind(('127.0.0.1',0));server.listen()
            port=server.getsockname()[1]
            with socket.create_connection(server.getsockname()) as client,server.accept()[0]:
                n=p.DarwinConnections({port})
                self.assertIn(os.getpid(),n.listeners[port])
                self.assertIn((os.getpid(),port,client.getsockname()[1]),n.links)
                self.assertFalse(n.has_forward(port))
            self.assertFalse(p.DarwinConnections({port}).links)

    def test_direct_only_idle_not_reported_as_broken_gateway(self):
        data=sample();data['direct_sessions']=[]
        with patch.object(r,'GATEWAY_SHA',''):
            self.assertEqual(r.map_snapshot(data,models(),False,101,[route()]),([],''))
            data['direct_note']='unavailable'
            self.assertEqual(r.map_snapshot(data,models(),False,101,[route()]),([],'unavailable'))

    def test_gateway_requires_connected_studio_tunnel_and_busy_engine(self):
        d=sample();d['direct_sessions']=[]
        d['gateway']=dict(base_url='http://127.0.0.1:19440/v1',upstream_base='http://127.0.0.1:19434/v1',
                          model_id='flash',source_sha256='a'*64,release='a'*12,active=True,upstream_active=True)
        d['sessions']=[dict(agent='DSH',session_id='one',title='Example',phase='active',
                            base_url=d['gateway']['base_url'],model_id='flash',owner_pid=2,request_connected=True)]
        m=models();f=dict(route(),remote_port=19434)
        with patch.object(r,'GATEWAY_SHA','a'*64):
            self.assertEqual(len(r.map_snapshot(d,m,True,101,[f])[0]),1)
            self.assertFalse(r.map_snapshot(d,m,True,101,[dict(f,connected=False)])[0])
            m[0]['busy']=False
            self.assertFalse(r.map_snapshot(d,m,True,101,[f])[0])
            m[0]['busy']=True
            d['direct_sessions']=sample()['direct_sessions']
            rows=r.map_snapshot(d,m,True,101,[f,route()])[0]
            self.assertEqual([x['confidence'] for x in rows],['uncertain','uncertain'])

    def test_recover_only_same_session_title(self):
        row=dict(host='mini',agent='Hermes · mini',session_id='s',title='s',confidence='live')
        fallback=dict(row,model_key='hermes:flash',title='Matched')
        for changes,wanted in [({},'Matched'),({'session_id':'wrong'},'s'),({'agent':'DSH · mini'},'s'),
                               ({'confidence':'uncertain'},'s'),({'model_key':'other'},'s')]:
            m=models()
            m[0].update(state='ready')
            with patch('live_requests.activities',return_value=({'hermes:flash':[row.copy()]},{})),patch.object(r,'remote_activity',return_value=([dict(fallback,**changes)],'')),patch.object(activity,'hermes_activity',return_value=([],'')),patch.object(activity,'hermes_cli_activity',return_value=([],'')),patch.object(activity,'dsh_activity',return_value=([],'')):
                activity.attach(m,pathlib.Path('/unused'))
                self.assertEqual(m[0]['activities'][0]['title'],wanted)
