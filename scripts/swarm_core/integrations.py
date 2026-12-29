"""Local integration inventory. Discovery never authenticates or contacts services."""

CATALOG = {
    "github": ("GitHub", "Repository and issue coordination", "External repository integration",
               "External authorization required", "Optional; overlaps Git and hosted CI"),
    "openai": ("OpenAI Developers", "API documentation and optional model access", "Separate API configuration",
               "Separate API authorization required", "ChatGPT access does not establish API entitlement"),
    "linear": ("Linear", "Optional issue and milestone synchronization", "Linear API or SDK",
               "Workspace authorization required", "Keep SQLite authoritative; map external IDs to avoid duplicates"),
    "redis": ("Redis", "Optional transient cache or event streams", "Redis service and client",
              "Not installed or connected by SWARM", "Defer until measured multiworker or cache need"),
}


def inventory():
    return [{"id": key, "name": name, "purpose": purpose, "dependencies": dependency,
             "authentication": auth, "assessment": assessment, "version": None,
             "connection": "not verified by local runtime", "permission_scope": [],
             "supported_actions": [], "health": "unknown", "last_success": None,
             "error": None, "classification": "optional external integration"}
            for key, (name, purpose, dependency, auth, assessment) in CATALOG.items()]
