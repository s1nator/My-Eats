"""Generate OpenAPI JSON for yc serverless api-gateway."""
import json
import sys

sa, mode, web, primary = sys.argv[1:]
front = ({"type": "serverless_containers", "container_id": web}
         if mode == "container" else {"type": "cloud_functions", "function_id": web})
api = {"type": "cloud_functions", "function_id": "${var.backend}"}


def operation(target):
    return {"x-yc-apigateway-integration": dict(target, service_account_id=sa),
            "responses": {"default": {"description": "My Eats"}}}


print(json.dumps({
    "openapi": "3.0.0", "info": {"title": "My Eats", "version": "1.0.0"},
    "x-yc-apigateway": {"variables": {"backend": {"default": primary}}},
    "paths": {
        "/": {"get": operation(front)},
        "/api/v1/menu": {"get": operation(api)},
        "/api/v1/orders": {"get": operation(api), "post": operation(api)},
        "/api/v1/orders/{id}/status": {
            "parameters": [{"name": "id", "in": "path", "required": True,
                            "schema": {"type": "string"}}],
            "patch": operation(api)
        }
    }
}))
