import unittest

from backend_config import default_registry


class RegistryTests(unittest.TestCase):
    def test_registry_contains_only_the_trellis_4gb_pipeline(self):
        models = default_registry()
        self.assertIn('trellis_text_4gb', models)
        self.assertNotIn('ollama_openscad', models)

    def test_trellis_4gb_fields(self):
        model = default_registry()['trellis_text_4gb']
        self.assertEqual(model.get('runtime'), 'trellis_docker')
        self.assertTrue(model.get('serviceRequired'))
        self.assertFalse(model.get('wslRequired'))
        self.assertGreaterEqual(int(model.get('minVRAM') or 0), 4)
        self.assertIn('textured-glb', model.get('capabilities', []))


if __name__ == '__main__':
    unittest.main()
