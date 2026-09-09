from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RenderConfigTests(unittest.TestCase):
    def test_render_blueprint_wires_database_url_and_storage_health_check(self):
        config = (ROOT / "render.yaml").read_text(encoding="utf-8")

        self.assertIn("databases:", config)
        self.assertIn("name: smart-scheduling-system-db", config)
        self.assertIn("healthCheckPath: /api/storage-info", config)
        self.assertIn("key: DATABASE_URL", config)
        self.assertIn("fromDatabase:", config)
        self.assertIn("property: connectionString", config)


if __name__ == "__main__":
    unittest.main()
