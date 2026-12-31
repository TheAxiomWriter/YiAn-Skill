"""Cross-pin setup safety without running any installed code."""
import hashlib
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

INSTALL=Path(__file__).resolve().parents[1]/'install.py'


class OfflinePair(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name).resolve()
        env=patch.dict(os.environ, {'HOME':str(self.home)},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.mod=runpy.run_path(str(INSTALL))['main'].__globals__
        self.mod['QA_ONLY']=True

    def invoke(self,*args):
        with patch.object(sys,'argv',[str(INSTALL),*args]):
            self.mod['main']()

    def test_no_network(self):
        for client in ('codex','muse','engine'):
            with patch.dict(self.mod,install_engine=lambda *a:self.fail('download attempted')):
                with self.assertRaisesRegex(SystemExit,'Offline QA'):
                    self.invoke(client,'--download')
        self.assertEqual(list(self.home.iterdir()),[])

    def test_preserve_known_readers(self):
        for client,directory in [('codex','.agents/skills/yian-browser'),
                                 ('muse','workspace/custom-skills/yian_browser')]:
            muse=client=='muse'
            target=self.home/directory
            old=self.mod['bundle'](muse)
            old['scripts/read.py']=b'previous pinned reader\n'
            self.mod['put'](target,old)
            self.mod['V012_INSTRUCTIONS'][muse]=hashlib.sha256(old['SKILL.md']).hexdigest()
            self.mod['V012'].update({k:hashlib.sha256(v).hexdigest() for k,v in old.items()})
            with self.assertRaisesRegex(SystemExit,'Cannot switch engine pins'):
                self.invoke(client,'--upgrade')
            self.assertTrue(all((target/k).read_bytes()==v for k,v in old.items()))
            # The official instruction-only path must still accept its existing allowlist.
            with patch.dict(self.mod,QA_ONLY=False):
                self.invoke(client,'--upgrade')
            self.assertEqual((target/'scripts/read.py').read_bytes(),self.mod['bundle'](muse)['scripts/read.py'])
            self.invoke(client,'--upgrade')


if __name__=='__main__':
    unittest.main()
