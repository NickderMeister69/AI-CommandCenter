from __future__ import annotations

from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from aicc.db import Base, current_revision, make_engine, run_migrations


def test_migrations_match_models(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    run_migrations(engine)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"Modelle und Migrationen weichen ab: {diff}"


def test_migrations_idempotent(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    run_migrations(engine)
    first = current_revision(engine)
    run_migrations(engine)
    assert current_revision(engine) == first == "0014"


def test_upgrade_keeps_existing_data(tmp_path: Path) -> None:
    """0001 → 0002 baut `tasks` neu auf; abhängige Daten dürfen dabei nicht verloren gehen."""
    from alembic import command
    from sqlalchemy import text

    from aicc.db import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    command.upgrade(alembic_config(engine), "0001")
    now = "2026-12-08 08:00:00+00:00"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO agents (id,name,provider,adapter_type,kind,enabled,status,capabilities,"
                "permissions,config,created_at,updated_at) "
                "VALUES ('a1','A','p','cli','local',1,'offline','[]','[]','{}',:n,:n)"
            ),
            {"n": now},
        )
        conn.execute(
            text(
                "INSERT INTO tasks (id,title,description,category,risk_level,priority,status,"
                "created_by_kind,responsible_agent_id,created_at,updated_at,version) "
                "VALUES ('t1','T','','other','low','normal','assigned','user','a1',:n,:n,1)"
            ),
            {"n": now},
        )
        conn.execute(
            text(
                "INSERT INTO task_assignments (task_id,agent_id,role,assigned_by_kind,reason,created_at) "
                "VALUES ('t1','a1','responsible','user','Grund',:n)"
            ),
            {"n": now},
        )
        conn.execute(
            text(
                "INSERT INTO messages (id,task_id,sender_kind,recipient_kind,message_type,content,artifacts,"
                "status,created_at) VALUES ('m1','t1','user','team','note','Hallo','[]','stored',:n)"
            ),
            {"n": now},
        )
    run_migrations(engine)
    assert current_revision(engine) == "0014"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM task_assignments")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM messages")).scalar() == 1
        assert conn.execute(text("SELECT project_id FROM tasks WHERE id='t1'")).scalar() is None
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_upgrade_0004_keeps_observed_sessions(tmp_path: Path) -> None:
    """0004 baut observed_sessions/observed_agents neu auf; Kinddaten (CASCADE) müssen erhalten bleiben."""
    from alembic import command
    from sqlalchemy import text

    from aicc.db import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    command.upgrade(alembic_config(engine), "0003")
    now = "2026-12-08 08:00:00+00:00"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO observed_sessions (id,source,account_label,capture,status,prompt_count,"
                "tool_count,error_count,started_at,last_event_at) "
                "VALUES ('s1','claude_code','privat','full','idle',1,1,0,:n,:n)"
            ),
            {"n": now},
        )
        conn.execute(
            text(
                "INSERT INTO observed_agents (session_id,agent_id,agent_type,status,tool_count,"
                "started_at,last_event_at) VALUES ('s1','main','Haupt-Agent','idle',1,:n,:n)"
            ),
            {"n": now},
        )
        conn.execute(
            text(
                "INSERT INTO observed_tool_calls (session_id,agent_id,tool_use_id,tool_name,status,"
                "started_at) VALUES ('s1','main','t1','Read','succeeded',:n)"
            ),
            {"n": now},
        )
    run_migrations(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM observed_agents")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM observed_tool_calls")).scalar() == 1
        row = conn.execute(text("SELECT input_tokens, api_request_count FROM observed_sessions")).one()
        assert tuple(row) == (0, 0)


def test_upgrade_0005_keeps_profiles_and_sessions(tmp_path: Path) -> None:
    """0005 ergänzt claude_profiles.mcp_registered und observed_delegations, ohne Daten zu verlieren."""
    from alembic import command
    from sqlalchemy import text

    from aicc.db import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'm5.db'}")
    command.upgrade(alembic_config(engine), "0004")
    now = "2026-12-08 08:00:00+00:00"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO claude_profiles (label,config_dir,capture,created_at) "
                "VALUES ('privat',NULL,'full',:n)"
            ),
            {"n": now},
        )
        conn.execute(
            text(
                "INSERT INTO observed_sessions (id,source,account_label,capture,status,prompt_count,"
                "tool_count,error_count,started_at,last_event_at) "
                "VALUES ('s1','claude_code','privat','full','idle',1,1,0,:n,:n)"
            ),
            {"n": now},
        )
    run_migrations(engine)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT label, mcp_registered FROM claude_profiles")).one() == ("privat", 0)
        conn.execute(
            text(
                "INSERT INTO observed_delegations (session_id,agent_id,task_id,created_at) "
                "VALUES ('s1','main','t1',:n)"
            ),
            {"n": now},
        )
        assert conn.execute(text("SELECT count(*) FROM observed_delegations")).scalar() == 1


def test_upgrade_0006_keeps_projects_and_enables_worktrees(tmp_path: Path) -> None:
    """0006 ergänzt projects.use_worktrees (Standard an) sowie task_worktrees/approvals ohne Datenverlust."""
    from alembic import command
    from sqlalchemy import text

    from aicc.db import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'm6.db'}")
    command.upgrade(alembic_config(engine), "0005")
    now = "2026-12-08 08:00:00+00:00"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id,name,path,description,check_commands,created_at,updated_at) "
                "VALUES ('p1','P','/x','','[]',:n,:n)"
            ),
            {"n": now},
        )
    run_migrations(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT name, use_worktrees FROM projects")).one() == ("P", 1)
        assert conn.execute(text("SELECT count(*) FROM approvals")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM task_worktrees")).scalar() == 0


# --- R6 / ADR 0026: Ausführungsversuche und höchstens ein aktiver Lauf je Aufgabe ---

_NOW = "2026-12-13 08:00:00+00:00"


def _engine_at_0009(tmp_path: Path):  # type: ignore[no-untyped-def]
    from alembic import command

    from aicc.db import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    command.upgrade(alembic_config(engine), "0009")
    return engine


def _insert_task(conn, task_id: str) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import text

    if conn.execute(text("SELECT count(*) FROM agents WHERE id='a1'")).scalar() == 0:
        conn.execute(
            text(
                "INSERT INTO agents (id,name,provider,adapter_type,kind,enabled,status,capabilities,"
                "permissions,config,created_at,updated_at) "
                "VALUES ('a1','A','p','cli','local',1,'offline','[]','[]','{}',:n,:n)"
            ),
            {"n": _NOW},
        )
    conn.execute(
        text(
            "INSERT INTO tasks (id,title,description,category,risk_level,priority,status,"
            "created_by_kind,responsible_agent_id,created_at,updated_at,version) "
            "VALUES (:id,'T','','other','low','normal','assigned','user','a1',:n,:n,1)"
        ),
        {"id": task_id, "n": _NOW},
    )


def _insert_run(conn, run_id: str, task_id: str, status: str) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import text

    conn.execute(
        text(
            "INSERT INTO runs (id,task_id,agent_id,status,started_by_kind,working_directory,command,"
            "output_lines,created_at) VALUES (:id,:t,'a1',:s,'user','.','[]',0,:n)"
        ),
        {"id": run_id, "t": task_id, "s": status, "n": _NOW},
    )


def _columns(engine, table: str) -> set[str]:  # type: ignore[no-untyped-def]
    with engine.connect() as conn:
        return {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}


def _index_sql(engine) -> str | None:  # type: ignore[no-untyped-def]
    with engine.connect() as conn:
        return conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='uq_runs_task_id_active'"
        ).scalar()


def test_0010_backfills_attempts_from_run_count(tmp_path: Path) -> None:
    from sqlalchemy import text

    engine = _engine_at_0009(tmp_path)
    with engine.begin() as conn:
        for t in ("t0", "t1", "t2"):
            _insert_task(conn, t)
        _insert_run(conn, "r1", "t1", "succeeded")
        _insert_run(conn, "r2", "t2", "failed")
        _insert_run(conn, "r3", "t2", "succeeded")
    run_migrations(engine)
    assert current_revision(engine) == "0014"
    with engine.connect() as conn:
        attempts = dict(conn.execute(text("SELECT id, attempts FROM tasks")).all())
        assert attempts == {"t0": 0, "t1": 1, "t2": 2}
        assert conn.execute(text("SELECT count(*) FROM runs WHERE failure_kind IS NOT NULL")).scalar() == 0


def test_0010_aborts_on_duplicate_active_runs_and_leaves_db_at_0009(tmp_path: Path) -> None:
    import pytest
    from sqlalchemy import text

    engine = _engine_at_0009(tmp_path)
    with engine.begin() as conn:
        _insert_task(conn, "t1")
        _insert_run(conn, "r1", "t1", "running")
        _insert_run(conn, "r2", "t1", "queued")
    with pytest.raises(RuntimeError, match="Migration 0010 abgebrochen"):
        run_migrations(engine)
    assert current_revision(engine) == "0009"
    assert "attempts" not in _columns(engine, "tasks")
    assert "failure_kind" not in _columns(engine, "runs")
    assert _index_sql(engine) is None
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM runs")).scalar() == 2  # Daten unverändert


def test_0010_active_index_has_exact_where_clause(tmp_path: Path) -> None:
    from aicc.domain.enums import ACTIVE_RUN_STATES

    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    run_migrations(engine)
    sql = _index_sql(engine)
    assert sql is not None
    assert sql.startswith("CREATE UNIQUE INDEX")
    states = ", ".join(f"'{s.value}'" for s in sorted(ACTIVE_RUN_STATES, key=lambda s: s.value))
    assert sql.endswith(f"ON runs (task_id) WHERE status IN ({states})"), sql


def test_0010_index_allows_only_one_active_run_per_task(tmp_path: Path) -> None:
    import pytest
    from sqlalchemy.exc import IntegrityError

    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    run_migrations(engine)
    with engine.begin() as conn:
        _insert_task(conn, "t1")
        _insert_task(conn, "t2")
        _insert_run(conn, "r1", "t1", "succeeded")
        _insert_run(conn, "r2", "t1", "failed")
        _insert_run(conn, "r3", "t1", "running")
        _insert_run(conn, "r4", "t2", "queued")  # andere Aufgabe, gleicher Agent: erlaubt
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed"), engine.begin() as conn:
        _insert_run(conn, "r5", "t1", "queued")


def test_0010_downgrade_and_upgrade_again_keep_data(tmp_path: Path) -> None:
    from alembic import command
    from sqlalchemy import text

    from aicc.db import alembic_config

    engine = _engine_at_0009(tmp_path)
    with engine.begin() as conn:
        _insert_task(conn, "t1")
        _insert_run(conn, "r1", "t1", "succeeded")
    run_migrations(engine)
    command.downgrade(alembic_config(engine), "0009")
    assert current_revision(engine) == "0009"
    assert "attempts" not in _columns(engine, "tasks")
    assert "failure_kind" not in _columns(engine, "runs")
    assert _index_sql(engine) is None
    run_migrations(engine)
    assert current_revision(engine) == "0014"
    assert _index_sql(engine) is not None
    with engine.connect() as conn:
        assert conn.execute(text("SELECT attempts FROM tasks WHERE id='t1'")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM runs")).scalar() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_run_failure_kind_is_validated_centrally() -> None:
    import pytest

    from aicc.domain.enums import FailureKind
    from aicc.models import Run

    assert Run(failure_kind=None).failure_kind is None
    for kind in FailureKind:
        assert Run(failure_kind=kind.value).failure_kind == kind.value
    with pytest.raises(ValueError, match="Unbekannte Fehlerart"):
        Run(failure_kind="gibt_es_nicht")


def _engine_at(tmp_path: Path, revision: str):  # type: ignore[no-untyped-def]
    from alembic import command

    from aicc.db import alembic_config

    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    command.upgrade(alembic_config(engine), revision)
    return engine


def _seed_0013(engine) -> None:  # type: ignore[no-untyped-def]
    """Aufgabe mit Teilaufgabe, Abhängigkeit, Läufen und Nachricht – alles hängt per FK an tasks."""
    from sqlalchemy import text

    with engine.begin() as conn:
        for t in ("t0", "t1", "t2"):
            _insert_task(conn, t)
        conn.execute(text("UPDATE tasks SET parent_id='t0' WHERE id IN ('t1','t2')"))
        conn.execute(text("INSERT INTO task_dependencies (task_id, depends_on_id) VALUES ('t2','t1')"))
        _insert_run(conn, "r1", "t1", "succeeded")
        _insert_run(conn, "r2", "t2", "failed")
        conn.execute(
            text(
                "INSERT INTO messages (id,task_id,sender_kind,recipient_kind,message_type,content,artifacts,"
                "status,created_at) VALUES ('m1','t0','user','team','note','Hallo','[]','stored',:n)"
            ),
            {"n": _NOW},
        )


_COUNT_TABLES = ("tasks", "task_dependencies", "runs", "messages", "agents")


def _counts(engine) -> dict[str, int]:  # type: ignore[no-untyped-def]
    from sqlalchemy import text

    with engine.connect() as conn:
        sql = {t: text(f"SELECT count(*) FROM {t}") for t in _COUNT_TABLES}  # noqa: S608 - feste Tabellennamen
        return {t: int(conn.execute(q).scalar_one()) for t, q in sql.items()}


def test_0014_adds_nullable_complexity_and_keeps_all_rows(tmp_path: Path) -> None:
    from sqlalchemy import text

    engine = _engine_at(tmp_path, "0013")
    _seed_0013(engine)
    before = _counts(engine)
    rows_sql = text("SELECT id, parent_id, status, version FROM tasks ORDER BY id")
    with engine.connect() as conn:
        tasks_before = conn.execute(rows_sql).all()
    assert "complexity" not in _columns(engine, "tasks")

    run_migrations(engine)

    assert current_revision(engine) == "0014"
    assert "complexity" in _columns(engine, "tasks")
    assert _counts(engine) == before
    with engine.connect() as conn:
        assert conn.execute(rows_sql).all() == tasks_before
        # Kein Backfill: der Altbestand bleibt nicht eingestuft.
        assert conn.execute(text("SELECT count(*) FROM tasks WHERE complexity IS NOT NULL")).scalar() == 0
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_0014_check_constraint_rejects_invalid_complexity(tmp_path: Path) -> None:
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    engine = _engine_at(tmp_path, "0014")
    with engine.begin() as conn:
        _insert_task(conn, "t1")
        for value in ("simple", "normal", "complex"):
            conn.execute(text("UPDATE tasks SET complexity=:v WHERE id='t1'"), {"v": value})
        conn.execute(text("UPDATE tasks SET complexity=NULL WHERE id='t1'"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("UPDATE tasks SET complexity='bogus' WHERE id='t1'"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("UPDATE tasks SET complexity='COMPLEX' WHERE id='t1'"))


def test_0014_downgrade_and_upgrade_again_keep_data(tmp_path: Path) -> None:
    from alembic import command
    from sqlalchemy import text

    from aicc.db import alembic_config

    engine = _engine_at(tmp_path, "0013")
    _seed_0013(engine)
    before = _counts(engine)
    run_migrations(engine)
    with engine.begin() as conn:
        conn.execute(text("UPDATE tasks SET complexity='simple' WHERE id='t1'"))

    command.downgrade(alembic_config(engine), "0013")
    assert current_revision(engine) == "0013"
    assert "complexity" not in _columns(engine, "tasks")
    assert _counts(engine) == before

    run_migrations(engine)
    assert current_revision(engine) == "0014"
    assert _counts(engine) == before
    with engine.connect() as conn:
        # Die Einstufung geht beim Downgrade verloren; nach erneutem Upgrade ist alles wieder NULL.
        assert conn.execute(text("SELECT count(*) FROM tasks WHERE complexity IS NOT NULL")).scalar() == 0
