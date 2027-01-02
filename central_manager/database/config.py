from settings.settings import settings

APP_MODELS = [
    "app.cameras.models",
    "app.groups.models",
    "app.hierarchy.models",
    "app.schedules.models",
    "app.nodes.models",
    "app.assignments.models",
    "app.recordings.models",
    "app.bookmarks.models",
    "app.events.models",
    "app.access.models",
    "app.auth.web",  # web_sessions (server-side web sign-in)
    "app.audit.models",
    "app.extapi.models",
    "app.extvideo.models",
    "app.field.models",
    "app.runtime.models",
    "app.eventstream.models",
    "app.license.models",
    "app.places.models",
]

# Used by both the application and Aerich (`aerich init -t database.config.TORTOISE_ORM`).
TORTOISE_ORM = {
    "connections": {"default": settings.db_url},
    "apps": {
        "models": {
            "models": [*APP_MODELS, "aerich.models"],
            "default_connection": "default",
        },
    },
    "use_tz": True,
    "timezone": "UTC",
}
