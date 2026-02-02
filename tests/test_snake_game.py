import unittest
from snake_game import initialize_game, run_snake_game, gameLoop

class TestSnakeGame(unittest.TestCase):

    def test_initialize_game(self):
        """Test if the game initializes without errors."""
        try:
            screen = initialize_game()
            self.assertIsNotNone(screen)
        except Exception as e:
            self.fail(f"Game initialization failed with error: {e}")

    def test_run_snake_game(self):
        """Test if the game loop runs for a limited number of iterations without crashing."""
        try:
            gameLoop(test_mode=True, iterations=5)
        except Exception as e:
            self.fail(f"Game loop failed with error: {e}")

if __name__ == "__main__":
    unittest.main()