"""Settings needed on hosting platforms (Railway / Vercel): the database URL they hand out, and CORS for the frontend's address."""
import re
from pathlib import Path

import pytest


def test_the_server_image_installs_what_the_multilingual_model_needs():
    """The Docker image installs only requirements.txt. XLM-R models (multi-davlan-hrl, the default for languages without their own model) build
    their tokenizer from SentencePiece, which needs protobuf; a laptop with protobuf installed for other reasons hides the gap (live server, 2 Dec)."""
    names = {re.split(r"[<>=\[ ;#]", line.strip(), maxsplit=1)[0].lower()
             for line in (Path(__file__).resolve().parents[1] / "requirements.txt").read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith("#")}
    assert {"protobuf", "sentencepiece", "psycopg2-binary"} <= names


@pytest.mark.parametrize("env, expected", [
    ({"POSTGRES_URL": "postgresql://u:p@h:5432/db"}, "postgresql+psycopg2://u:p@h:5432/db"),        # no driver: the installed one
    ({"DATABASE_URL": "postgresql://u:p@h:5432/railway"}, "postgresql+psycopg2://u:p@h:5432/railway"),  # Railway's name for it
    ({"DATABASE_URL": "postgres://u:p@h:5432/db"}, "postgresql+psycopg2://u:p@h:5432/db"),           # old scheme, refused by SQLAlchemy 2
    ({"POSTGRES_URL": "postgresql+psycopg2://u:p@h/db"}, "postgresql+psycopg2://u:p@h/db"),
    ({"POSTGRES_URL": "postgresql+psycopg://u:p@h/db"}, "postgresql+psycopg://u:p@h/db"),             # a chosen driver is kept
    ({"POSTGRES_URL": "sqlite:///x.db", "DATABASE_URL": "postgresql://other"}, "sqlite:///x.db"),     # an explicit POSTGRES_URL wins
    ({"POSTGRES_URL": "  ", "DATABASE_URL": ""}, "postgresql+psycopg2://postgres:postgres@localhost:5432/annotationtool"),
])
def test_database_url(main_module, env, expected):
    assert main_module.database_url(env) == expected


@pytest.mark.parametrize("url", ["postgresql://u:p@h:5432/db", "postgres://u:p@h:5432/db"])
def test_a_url_without_a_driver_uses_psycopg2_whatever_sqlalchemy_would_pick(main_module, url):
    """SQLAlchemy 2.1 picks psycopg 3 for "postgresql://"; only psycopg2 is in requirements.txt (the live server failed to start on this)."""
    from sqlalchemy import create_engine
    engine = create_engine(main_module.database_url({"POSTGRES_URL": url}))         # no connection is made
    assert engine.dialect.driver == "psycopg2"
    engine.dispose()


def _cors(main_module):
    return next(m for m in main_module.app.user_middleware if m.cls.__name__ == "CORSMiddleware")


def test_cors_stays_strict_by_default(main_module, client):
    assert _cors(main_module).kwargs["allow_origin_regex"] is None
    ask = {"Access-Control-Request-Method": "POST"}
    allowed = client.options("/api/auth/login", headers={"Origin": "http://localhost:8081", **ask})
    refused = client.options("/api/auth/login", headers={"Origin": "https://evil-annotation-tool.vercel.app", **ask})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:8081"
    assert "access-control-allow-origin" not in refused.headers


def test_the_documented_vercel_preview_pattern():
    """The example in main.py / README / .env.example: the team's real preview addresses match, other teams' and look-alike addresses do not.
    It is NOT airtight, and the docs say so: a Vercel project named to fit the pattern would match (last assertion)."""
    from pathlib import Path
    pattern_text = r"^https://annotation-tool-[a-z0-9-]+-annotation-tool1\.vercel\.app$"
    root = Path(__file__).resolve().parents[2]
    for doc in ("backend/main.py", "backend/.env.example", "README.md", "deploy/oracle/.env.example"):   # every place that shows it
        assert pattern_text in (root / doc).read_text(encoding="utf-8"), doc
    pattern = re.compile(pattern_text)
    for ok in ("https://annotation-tool-gwzm0o7p4-annotation-tool1.vercel.app", "https://annotation-tool-3juh9ov7e-annotation-tool1.vercel.app",
               "https://annotation-tool-git-main-annotation-tool1.vercel.app"):           # real preview / branch addresses of the team
        assert pattern.fullmatch(ok)
    for bad in ("https://annotation-tool-chi-eight.vercel.app",                            # production: belongs in CORS_ORIGINS, exactly
                "https://annotation-tool-x-otherteam.vercel.app", "http://annotation-tool-a-annotation-tool1.vercel.app",
                "https://annotation-tool-a-annotation-tool1.vercel.app.evil.com", "https://evil.com/?annotation-tool-a-annotation-tool1.vercel.app",
                "https://my-annotation-tool-a-annotation-tool1.vercel.app"):
        assert not pattern.fullmatch(bad)
    assert pattern.fullmatch("https://annotation-tool-x-annotation-tool1.vercel.app")   # known limit: a project with this name would match


def test_secrets_published_in_the_repository_are_refused(main_module):
    """docker-compose.yml (local development) ships a 45-character default secret; anyone can read it, so it must never sign real tokens."""
    import re
    from pathlib import Path
    compose = (Path(main_module.__file__).resolve().parents[1] / "docker-compose.yml")
    if compose.exists():
        defaults = re.findall(r"JWT_SECRET:\s*\$\{JWT_SECRET:-([^}]*)\}", compose.read_text(encoding="utf-8"))
        assert defaults, "docker-compose.yml changed how it writes JWT_SECRET: update this test so it still checks the default"
        for default in defaults:
            assert default in main_module._UNSAFE_SECRETS
    assert "annotationtool_jwt_secret_dev_key_32chars_min!" in main_module._UNSAFE_SECRETS
