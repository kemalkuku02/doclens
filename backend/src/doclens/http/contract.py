"""Describe the same loopback session and preconditions enforced by http.access."""

from typing import Any

from fastapi import FastAPI


class DocLensAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        if self.openapi_schema is not None:
            return self.openapi_schema
        schema = super().openapi()
        components = schema["components"]
        components["securitySchemes"] = {
            f"{profile}Session": {
                "type": "apiKey",
                "in": "cookie",
                "name": f"doclens_{profile}",
            }
            for profile in ("demo", "test", "local")
        }
        components["schemas"]["RequestError"] = {
            "type": "object",
            "required": ["error"],
            "properties": {"error": {"$ref": "#/components/schemas/ErrorInfo"}},
        }
        for path, methods in schema["paths"].items():
            for method, operation in methods.items():
                public = path.endswith(("/profile", "/sessions", "/live", "/ready"))
                if not public:
                    operation["security"] = [
                        {key: []} for key in components["securitySchemes"]
                    ]
                if method in {"delete", "post", "patch", "put"}:
                    required = ["Origin"]
                    optional = []
                    if not public:
                        required += ["Idempotency-Key", "X-CSRF-Token"]
                        if (
                            "{invoice_id}" in path
                            or "{job_id}" in path
                            or path.endswith(("/decisions", "/reverse", "/returns"))
                        ):
                            required.append("If-Match")
                        elif path.endswith("/commit"):
                            optional.append("If-Match")
                    for header in required + optional:
                        operation.setdefault("parameters", []).append(
                            {
                                "name": header,
                                "in": "header",
                                "required": header in required,
                                "schema": {"type": "string"},
                            }
                        )
                responses = operation["responses"]
                for status in ("401", "403", "404", "409", "422", "428", "503"):
                    responses[status] = {
                        "description": "Ошибка запроса",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/RequestError"}
                            }
                        },
                    }
                if (
                    ("{invoice_id}" in path or "{job_id}" in path)
                    and "200" in responses
                    and "/versions/" not in path
                    and not path.endswith("/history")
                ):
                    responses["200"]["headers"] = {
                        "ETag": {
                            "description": "Версия счёта",
                            "schema": {"type": "string"},
                        }
                    }
        return schema
