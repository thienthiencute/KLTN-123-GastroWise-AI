import modal

app = modal.App("gastrowise-ai")

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libgl1", "libglib2.0-0")
    .pip_install_from_requirements("requirements.txt")
    .add_local_dir(
        ".",
        remote_path="/root/app",
        ignore=[".venv", "__pycache__", ".git", ".env", ".DS_Store"],
    )
)


@app.function(
    image=image,
    memory=2048,
    secrets=[modal.Secret.from_name("gastrowise-ai-secrets")],
    scaledown_window=60,
)
@modal.asgi_app()
def fastapi_app():
    import os
    import sys

    os.chdir("/root/app")
    if "/root/app" not in sys.path:
        sys.path.insert(0, "/root/app")

    from main import app as web_app

    return web_app
