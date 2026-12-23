"""Render runs gunicorn main:app from the repository root."""
# No admin control socket is required on the ephemeral web instance.
control_socket_disable = True
# Both the login limiter and the small background drain are process-local.
workers = 1
