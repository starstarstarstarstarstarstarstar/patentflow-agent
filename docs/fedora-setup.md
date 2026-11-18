# Fedora setup

Target: a Fedora workstation with Python 3.11 or newer and LM Studio for local models. These steps have not yet been run end to end on Fedora; the test suite was run on Linux with Python 3.13.

## 1. System packages

```bash
sudo dnf install -y python3 python3-pip python3-devel git sqlite
python3 --version            # 3.11+ (Fedora ships 3.12/3.13)
python3 -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)'); print('fts5 ok')"
```

## 2. Project

```bash
cd ~/Projects/patentflow-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e ".[dev]"
cp .env.example .env         # edit as needed; never commit .env
pytest                        # all tests run offline
```

## 3. Offline demo

```bash
patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?" --out var/reports
```

## 4. Local model

Install LM Studio (AppImage from lmstudio.ai), load a model, and start its server (Developer tab,
or `~/.lmstudio/bin/lms server start`). Then see [local-models.md](local-models.md).

```bash
patentflow models            # should list the loaded model ids
```

## 5. API and UI

```bash
patentflow serve &           # http://127.0.0.1:8000/docs
patentflow ui                # http://localhost:8501
```

Both bind to localhost. If you open them to the network, put them behind a reverse proxy with
authentication; there is no built-in login.

## 6. USPTO full text

```bash
echo 'USPTO_ODP_API_KEY=your-key' >> .env
patentflow pgpub-list --from 2026-10-01 --to 2026-10-31
patentflow pgpub-download --file ipa261029.zip --ingest --keep "sodium|Na-ion|hard carbon"
patentflow providers         # uspto_bulk_xml should show a document count
patentflow run "..." --provider uspto_bulk_xml --llm openai_compatible
```

Disk: keep `data/uspto_bulk/` on a drive with room for the weekly zips; the SQLite index is much
smaller when you use `--keep`.

## SELinux and firewalld

Nothing special is needed for localhost use. If you serve the API to other machines:
`sudo firewall-cmd --add-port=8000/tcp --permanent && sudo firewall-cmd --reload`.
