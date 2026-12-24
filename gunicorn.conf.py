"""Render runs gunicorn main:app from the repository root."""

# No admin control socket is required on the ephemeral web instance.
control_socket_disable = True
# Both the login limiter and the small background drain are process-local.
workers = 1


def post_worker_init(worker):
    import os
    import threading

    if os.getenv("RENDER") == "true" and os.getenv("IS_PULL_REQUEST") != "true":
        from utils.rollout import run

        threading.Thread(target=run, args=(worker.log,), daemon=True).start()
