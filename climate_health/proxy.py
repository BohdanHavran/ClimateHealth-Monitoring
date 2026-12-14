"""Trust the forwarded client address only behind the AWS proxies."""

import os


def trust_proxies(app, env=os.environ):
    # CloudFront appends the viewer address to X-Forwarded-For and the ALB then appends
    # CloudFront's, so the client is second from the right. The ALB admits only CloudFront.
    # Not werkzeug's ProxyFix: it parses quotes, so a client-sent '"' makes it drop the header.
    if env.get("CLIMATE_ENV", "local") != "aws":
        return
    wsgi_app = app.wsgi_app

    def middleware(environ, start_response):
        hops = environ.get("HTTP_X_FORWARDED_FOR", "").rsplit(",", 2)
        if len(hops) >= 2:
            environ["REMOTE_ADDR"] = hops[-2].strip()
        return wsgi_app(environ, start_response)

    app.wsgi_app = middleware
