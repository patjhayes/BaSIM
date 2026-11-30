from fastapi import FastAPI


def test_import_main():
    from src.api.main import app

    assert isinstance(app, FastAPI)
