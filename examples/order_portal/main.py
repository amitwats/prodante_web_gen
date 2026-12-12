from pathlib import Path

from rhcframe import create_app

app = create_app(Path(__file__).parent / "app.yaml")
