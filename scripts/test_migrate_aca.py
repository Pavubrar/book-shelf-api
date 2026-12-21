"""Exercise the real Bash launcher against a fake az executable, entirely offline."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("migrate-aca.sh")
IMAGE = "acrbooks8520acaa4d.azurecr.io/bookshelf-api@sha256:" + "a" * 64
FAKE_AZ = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
def option(name):
    return args[args.index(name)+1]
if args[:3] == ['containerapp', 'job', 'show']:
    print(os.environ['RID'] if option('--query') == 'id' else os.environ['TEMPLATE'])
elif args[:3] == ['containerapp', 'job', 'start']:
    # Model the incomplete execution template observed in Run 221.
    partial = {'name': option('--container-name'), 'image': option('--image'),
               'resources': {'cpu': 0.5}}
    Path('submitted').write_text(json.dumps({'containers': [partial]}))
    print('job-migration-this-run')
elif args[0] == 'rest':
    assert option('--method') == 'post'
    assert option('--url').startswith('https://management.azure.com'+os.environ['RID']+'/start?')
    Path('submitted').write_text(Path(option('--body')[1:]).read_text())
    print('job-migration-this-run')
elif args[:4] == ['containerapp', 'job', 'execution', 'show']:
    assert option('--job-execution-name') == 'job-migration-this-run'
    print(os.environ['RESULT'])
else:
    sys.exit('Unexpected az operation: ' + args[0])
"""


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        az = self.root / "az"
        az.write_text(FAKE_AZ)
        az.chmod(0o700)
        self.submitted = self.root / "submitted"
        self.container = {
            "name": "job", "image": "old", "args": ["migrate"],
            "resources": {"cpu": 0.25, "memory": "0.5Gi"},
            "env": [
                {"name": "RunMigrations", "value": "true"},
                {"name": "ConnectionStrings__DefaultConnection", "secretRef": "sql"},
                {"name": "AZURE_CLIENT_ID", "value": "test-identity"},
            ],
        }
        self.container.update(imageType="CloudBuild", probes=[])
        self.container["resources"]["ephemeralStorage"] = ""
        self.template = {"containers": [self.container], "volumes": [], "initContainers": None}

    def launch(self, image=IMAGE, result="Succeeded"):
        env = dict(os.environ, PATH=str(self.root)+os.pathsep+os.environ["PATH"],
                   RESULT=result, TEMPLATE=json.dumps(self.template),
                   RID="/subscriptions/f1c89731-86b0-4cd4-bd2d-f2347c1d62d2/resourceGroups/rg-migration-dev/providers/Microsoft.App/jobs/job-migration")
        return subprocess.run(["bash", str(SCRIPT.resolve()), image], cwd=self.root,
                              env=env, capture_output=True, text=True, timeout=10)

    def test_execution_preserves_required_settings_and_omits_job_only_fields(self):
        run = self.launch()
        self.assertEqual(run.returncode, 0, run.stderr)
        expected = {"containers": [{
            "image": IMAGE, "name": "job", "args": ["migrate"],
            "resources": {"cpu": 0.25, "memory": "0.5Gi"},
            "env": self.container["env"],
        }]}
        self.assertEqual(json.loads(self.submitted.read_text()), expected)
        self.assertIn("job-migration-this-run: Succeeded", run.stdout)

    def test_missing_required_setting_blocks_start(self):
        for item in list(self.container["env"]):
            with self.subTest(setting=item["name"]):
                self.container["env"].remove(item)
                self.assertNotEqual(self.launch().returncode, 0)
                self.assertFalse(self.submitted.exists())
                self.container["env"].append(item)

    def test_unsupported_dependencies_block_start(self):
        for key in ("volumes", "initContainers"):
            with self.subTest(field=key):
                self.template[key] = [{"name": "required"}]
                self.assertNotEqual(self.launch().returncode, 0)
                self.assertFalse(self.submitted.exists())
                self.template[key] = []

    def test_disabled_migrations_block_start(self):
        self.container["env"][0]["value"] = "false"
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertFalse(self.submitted.exists())

    def test_mutable_tag_blocks_start(self):
        self.assertNotEqual(self.launch("bookshelf-api:latest").returncode, 0)
        self.assertFalse(self.submitted.exists())

    def test_failed_execution_fails_pipeline(self):
        run = self.launch(result="Failed")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("job-migration-this-run: Failed", run.stdout)


if __name__ == "__main__":
    unittest.main()
