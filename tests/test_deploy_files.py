"""The deployment files, read as text and checked. No container is started by these tests.

What a test here shows is that a FILE says something (the image names a user that is not
root, compose opens one port). Whether the containers then behave that way is shown by the
end-to-end run against the real containers (docs/cloud/DEPLOY.md, section "What was run").
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
WORKFLOWS = ROOT / ".github" / "workflows"
DOCKERFILES = [
    DEPLOY / "app.Dockerfile",
    DEPLOY / "web.Dockerfile",
    DEPLOY / "e2e" / "model.Dockerfile",
]
# Compose services that run OUR images (the database is the stock PostgreSQL image).
OURS = ("init", "service", "worker", "web")


class ComposeLoader(yaml.SafeLoader):
    """YAML as compose reads it: `!override` is compose's own mark for "replace this list"."""


ComposeLoader.add_constructor("!override", lambda loader, node: loader.construct_sequence(node))


def compose(name: str) -> dict:
    return yaml.load((DEPLOY / name).read_text(), Loader=ComposeLoader)  # noqa: S506 (a safe loader)


def stages(path: Path) -> dict[str, list[str]]:
    """The lines of each stage of a Dockerfile, by stage name.

    A stage starts at a `FROM` line. `FROM x AS name` names it; a stage with no name gets
    the file's name. A stage built `FROM` an earlier stage starts with that stage's lines,
    because it inherits its user and its healthcheck.
    """
    found: dict[str, list[str]] = {}
    current = ""
    for line in path.read_text().splitlines():
        start = re.match(r"FROM\s+(\S+)(?:\s+AS\s+(\S+))?", line, flags=re.I)
        if start:
            current = start.group(2) or path.name
            found[current] = list(found.get(start.group(1), []))
        elif current:
            found[current].append(line.strip())
    return found


def shipped_stages() -> list[tuple[str, list[str]]]:
    """Every stage that becomes an image somebody runs (the `build` stages are thrown away)."""
    return [
        (f"{path.name}:{name}", lines)
        for path in DOCKERFILES
        for name, lines in stages(path).items()
        if name != "build"
    ]


def test_every_image_runs_as_a_numbered_user_that_is_not_root():
    shipped = shipped_stages()
    assert len(shipped) == 4  # service, worker, web, the e2e stand-in
    for name, lines in shipped:
        users = [line.split()[1] for line in lines if line.startswith("USER ")]
        assert users, f"{name} never says USER, so it would run as root"
        # The LAST one counts: the worker goes to root to install two libraries and back.
        uid = users[-1].split(":")[0]
        assert uid.isdigit() and int(uid) >= 1000, f"{name} ends as user {users[-1]!r}"


def test_every_image_has_a_healthcheck():
    for name, lines in shipped_stages():
        assert any(line.startswith("HEALTHCHECK ") for line in lines), f"{name} has no HEALTHCHECK"


def test_the_images_are_built_from_an_allow_list():
    # The first rule leaves everything out; what follows lets a few things back in. So a new
    # folder with something private in it is NOT sent to `docker build` by default.
    rules = [
        line
        for line in (ROOT / ".dockerignore").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert rules[0] == "*"
    let_in = {rule[1:] for rule in rules if rule.startswith("!")}
    assert not let_in & {"var", "data", ".git", "CLAUDE.md", "tests", "datasets"}


def test_compose_publishes_one_port_on_this_machine_only():
    for name in ("compose.yaml", "compose.e2e.yaml"):
        published = {
            service: body["ports"]
            for service, body in compose(name)["services"].items()
            if "ports" in body
        }
        if name == "compose.yaml":
            assert published == {"web": ["127.0.0.1:8650:8080"]}
        else:
            assert published == {}
    # Production opens the two web ports and nothing else: not the database, not the service.
    prod = compose("compose.prod.yaml")["services"]
    assert {service for service, body in prod.items() if "ports" in body} == {"web"}
    assert prod["web"]["ports"] == ["80:8080", "443:8443"]


def test_compose_holds_no_password():
    secret_name = re.compile(r"PASSWORD|SECRET|API_KEY|TOKEN")
    only_a_reference = re.compile(r"^\$\{[A-Z_]+(:[?-][^}]*)?\}$")
    seen = 0
    for name in ("compose.yaml", "compose.e2e.yaml", "compose.prod.yaml"):
        for service, body in compose(name)["services"].items():
            for key, value in (body.get("environment") or {}).items():
                if secret_name.search(key):
                    seen += 1
                    assert only_a_reference.match(str(value)), (
                        f"{name} {service} {key} holds a value"
                    )
                if key.endswith("DATABASE_URL"):
                    seen += 1
                    # user:password@host, and the password is a reference to the environment.
                    assert re.search(r"://\w+:\$\{POSTGRES_PASSWORD:\?[^}]*\}@", value), value
    assert seen >= 6
    # The example file for production names every secret and gives none a value.
    for line in (DEPLOY / "prod.env.example").read_text().splitlines():
        key, _, value = line.partition("=")
        if not line.startswith("#") and secret_name.search(key):
            assert value == "", f"prod.env.example gives {key} a value"


def test_our_containers_start_without_special_rights():
    services = compose("compose.yaml")["services"]
    for name in OURS:
        assert services[name]["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in services[name]["security_opt"], name
    # The service cannot change its own files while it runs.
    assert services["service"]["read_only"] is True
    # Nothing starts before the tables are there and the start-up job ended without an error.
    for name in ("service", "worker"):
        assert services[name]["depends_on"]["init"]["condition"] == "service_completed_successfully"


def test_the_web_server_sends_a_content_policy():
    caddyfile = (DEPLOY / "Caddyfile").read_text()
    policy = re.search(r'Content-Security-Policy "([^"]+)"', caddyfile)
    assert policy, "the web server sends no Content-Security-Policy"
    rules = dict(rule.strip().split(" ", 1) for rule in policy.group(1).split(";"))
    assert rules["default-src"] == "'self'"
    assert rules["script-src"] == "'self'"
    assert rules["frame-ancestors"] == "'none'"
    assert rules["object-src"] == "'none'"
    for weak in ("unsafe-inline", "unsafe-eval", "*", "http:", "https:"):
        assert weak not in policy.group(1), f"the policy allows {weak}"
    # One way through to the service, and only for the API's paths.
    assert caddyfile.count("reverse_proxy") == 1
    assert "@service path /v1/* /health" in caddyfile
    assert "admin off" in caddyfile


def test_forwarded_headers_are_believed_from_the_named_proxy_only():
    from prooflayer_cloud.__main__ import server_config
    from prooflayer_cloud.settings import CloudSettings

    async def app(scope, receive, send):  # server_config only stores it
        return None

    url = "postgresql+psycopg://user:word@127.0.0.1/none"
    # Not set: the header is believed from nobody, as before this setting existed.
    alone = server_config(app, CloudSettings(database_url=url))
    assert alone.proxy_headers is False
    # Set: believed from that ONE address.
    behind = server_config(app, CloudSettings(database_url=url, trusted_proxy="172.31.86.10"))
    assert behind.proxy_headers is True
    assert behind.forwarded_allow_ips == "172.31.86.10"
    # "Everybody", a range and a name are refused: each would let a stranger pick the
    # address the rate limits count.
    for too_wide in ("*", "172.31.86.0/24", "web", "172.31.86.10,10.0.0.1"):
        with pytest.raises(ValueError):
            CloudSettings(database_url=url, trusted_proxy=too_wide)
    # And compose names the web container's own fixed address, nothing wider.
    services = compose("compose.yaml")["services"]
    named = services["service"]["environment"]["PROOFLAYER_CLOUD_TRUSTED_PROXY"]
    assert named == services["web"]["networks"]["inside"]["ipv4_address"]


def workflow(name: str) -> dict:
    loaded = yaml.safe_load((WORKFLOWS / name).read_text())
    # YAML reads the bare word `on` as the value True; GitHub reads it as the word.
    loaded["on"] = loaded.pop(True)
    return loaded


def test_ci_has_the_jobs_the_brief_names():
    ci = workflow("tests.yml")
    assert set(ci["jobs"]) >= {"lint", "unit", "integration", "web", "images", "e2e"}
    assert ci["permissions"] == {"contents": "read"}
    database = ci["jobs"]["integration"]["services"]["postgres"]
    assert database["image"].startswith("pgvector/pgvector:pg16")
    # The integration job must FAIL when the database tests were skipped: a skip is not a pass.
    steps = "\n".join(str(step.get("run", "")) for step in ci["jobs"]["integration"]["steps"])
    assert "PostgreSQL is not" in steps or "skipped" in steps.lower()
    # Nothing in CI deploys or pushes an image.
    text = (WORKFLOWS / "tests.yml").read_text()
    assert "docker push" not in text and "secrets." not in text


def test_the_deploy_job_is_manual_and_stops_without_secrets():
    deploy = workflow("deploy.yml")
    # Started by a person pressing a button, never by a push, a pull request or a clock.
    assert set(deploy["on"]) == {"workflow_dispatch"}
    assert deploy["permissions"] == {"contents": "read"}
    (job,) = deploy["jobs"].values()
    first, *rest = job["steps"]
    assert first["id"] == "gate" and "ready=false" in first["run"]
    assert rest, "the job has nothing after the gate"
    for step in rest:
        assert step["if"] == "steps.gate.outputs.ready == 'true'", step.get("name")
    # A secret reaches a script through the environment, never pasted into the script text.
    for step in job["steps"]:
        assert "${{ secrets." not in step.get("run", "")
        assert "${{ inputs." not in step.get("run", "")


def test_security_doc_names_only_tests_that_exist():
    text = (ROOT / "docs" / "cloud" / "SECURITY.md").read_text()
    named = set(re.findall(r"`(tests/[\w/]+\.py)::(\w+)`", text))
    assert len(named) >= 50, "SECURITY.md should name the test for each control"
    missing = [
        f"{path}::{test}"
        for path, test in sorted(named)
        if not re.search(rf"^def {test}\(", (ROOT / path).read_text(), flags=re.M)
    ]
    assert missing == []
