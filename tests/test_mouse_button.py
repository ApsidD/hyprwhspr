"""Mouse button listener: device selection, event parsing and the game check."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'contrib/mouse-button/hyprwhspr-mouse-button.py'
spec = importlib.util.spec_from_file_location('mouse_button', SCRIPT)
mouse_button = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mouse_button)
FORWARD = mouse_button.BUTTONS['forward']


class MouseButtonTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def device(self, name, vendor, product, keys):
        base = self.root / name / 'device'
        (base / 'id').mkdir(parents=True)
        (base / 'capabilities').mkdir()
        (base / 'id/vendor').write_text(vendor + '\n')
        (base / 'id/product').write_text(product + '\n')
        (base / 'capabilities/key').write_text(keys + '\n')

    def test_only_the_chosen_mouse_is_selected(self):
        self.device('event12', '1532', '0290', '3f0000 0 0 0 0')
        self.device('event10', '1532', '0290', 'e080ffdf01cfffff fffffffffffffffe')
        self.device('event28', '3554', 'f53e', '1f0000 0 0 0 0')
        # The same mouse while the button is remapped to F24
        self.device('event13', '1532', '0290', 'f0000 4 0 0 0')
        self.assertEqual(mouse_button.find_nodes('1532', '0290', (FORWARD, mouse_button.KEY_F24), self.root),
                         {'event12', 'event13'})
        self.assertEqual(mouse_button.find_nodes('1532', '0290', (FORWARD,), self.root), {'event12'})

    def test_only_a_press_of_the_chosen_button_counts(self):
        def event(kind, code, value):
            return mouse_button.EVENT.pack(0, 0, kind, code, value)

        self.assertTrue(mouse_button.is_press(event(1, FORWARD, 1) + event(0, 0, 0), (FORWARD,)))
        self.assertTrue(mouse_button.is_press(event(1, mouse_button.KEY_F24, 1), (FORWARD, mouse_button.KEY_F24)))
        self.assertFalse(mouse_button.is_press(event(1, mouse_button.KEY_F24, 1), (FORWARD,)))
        self.assertFalse(mouse_button.is_press(event(1, FORWARD, 0), (FORWARD,)))
        self.assertFalse(mouse_button.is_press(event(1, 0x113, 1) + event(2, 0, 1), (FORWARD,)))

    def test_game_is_found_by_exact_process_name(self):
        for pid, name in (('10', 'bash'), ('11', 'dota2')):
            (self.root / pid).mkdir()
            (self.root / pid / 'comm').write_text(name + '\n')
        (self.root / '9').mkdir()
        (self.root / '9/comm').write_bytes(b'\xff\xfe\n')  # names need not be UTF-8
        self.assertTrue(mouse_button.running({'dota2'}, self.root))
        self.assertFalse(mouse_button.running({'dota'}, self.root))
        self.assertFalse(mouse_button.running(set(), self.root))


if __name__ == '__main__':
    unittest.main()
