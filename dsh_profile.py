"""Read one DSH profile and preserve its native patch structure on edits."""
import copy
import yaml

DEFAULT = 'agent-default-model'
ROUTES = 'llm-pi-ai'


def entries(path):
    rows = yaml.safe_load(path.read_text()) if path.exists() else []
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError('Invalid DSH profile')
    return rows


class Profile:
    def __init__(self, home, desktop):
        self.home = home
        self.name = 'desktop' if desktop else 'web'
        profile = home/'profiles'/self.name/'cordis.patch.yml'
        legacy = home/'settings.yaml'
        self.patch = profile.exists() or (profile.parent.is_dir() and not legacy.exists())
        self.path = profile if self.patch else legacy
        self.source = self.name if self.patch else 'legacy'
        self.shared = home/'cordis.patch.yml'
        if self.patch:
            # Never silently edit a lower-priority setting shadowed by a shared patch.
            if any(r.get('id') in (DEFAULT, ROUTES) for r in entries(self.shared)):
                raise ValueError('Overlapping shared DSH configuration')
            self.document = entries(self.path)
            self.config = {}
            for row in self.document:
                key = row.get('id')
                if key not in (DEFAULT, ROUTES):
                    continue
                if key in self.config or row.get('disabled') or row.get('remove'):
                    raise ValueError('Ambiguous or disabled DSH entry')
                self.config[key] = copy.deepcopy(row.get('config', {}))
        else:
            if (home/'settings.yaml.imported').exists() and not legacy.exists():
                raise ValueError('Missing migrated DSH profile')
            self.document = yaml.safe_load(legacy.read_text()) if legacy.exists() else {}
            if self.document is None:
                self.document = {}
            if not isinstance(self.document, dict):
                raise ValueError('Invalid DSH settings')
            self.config = copy.deepcopy(self.document)
        if any(not isinstance(self.config.get(k, {}), dict) for k in (DEFAULT, ROUTES)):
            raise ValueError('Invalid DSH entry configuration')

    def render(self, config):
        if not self.patch:
            return config
        result = copy.deepcopy(self.document)
        for key in (DEFAULT, ROUTES):
            row = next((r for r in result if r.get('id') == key), None)
            if key not in config:
                if row is not None:
                    result.remove(row)
                continue
            if row is None:
                row = {'id':key, 'name':'@deepseek-ai/dsh-'+key}
                result.append(row)
            row['config'] = config[key]
        return result

    def encode(self, config):
        current = Profile(self.home, self.name == 'desktop')
        if self.path != current.path or self.document != current.document:
            raise ValueError('DSH settings changed')
        expected = self.render(config)
        text = yaml.safe_dump(expected, allow_unicode=True, sort_keys=False)
        if yaml.safe_load(text) != expected:
            raise ValueError('DSH settings cannot round trip')
        return text
