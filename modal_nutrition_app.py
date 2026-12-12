"""Separate Modal app for the Nutrition API (AI Nutrition milestone N2b, Q140).

NOT deployed by CI or by this repository. Deploy only after approval:
    modal secret create gastrowise-ai-nutrition-secrets INTERNAL_AI_KEY=...
    modal deploy modal_nutrition_app.py

Kept apart from `modal_app.py` (`gastrowise-ai`, business A): it ships only the
code and data the nutrition routes need (no `best.pt`, no torch, no MongoDB
credentials), so a failure or redeploy here cannot affect `/predict-food`.
"""

import modal

app = modal.App("gastrowise-ai-nutrition")

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install_from_requirements("requirements-nutrition.txt")
    .add_local_file("nutrition_main.py", remote_path="/root/app/nutrition_main.py")
    .add_local_dir("app", remote_path="/root/app/app", ignore=["**/__pycache__"])
    .add_local_dir("data/nutrition", remote_path="/root/app/data/nutrition")
)


@app.function(
    image=image,
    memory=512,
    # Only INTERNAL_AI_KEY is needed; no database secret.
    secrets=[modal.Secret.from_name("gastrowise-ai-nutrition-secrets")],
    scaledown_window=60,
)
@modal.asgi_app()
def fastapi_app():
    import os
    import sys

    os.chdir("/root/app")
    if "/root/app" not in sys.path:
        sys.path.insert(0, "/root/app")

    from nutrition_main import app as web_app

    return web_app
