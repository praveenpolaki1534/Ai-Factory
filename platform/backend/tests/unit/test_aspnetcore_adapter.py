"""The ASP.NET Core adapter (08 §E3, 10 E7.8) and TRX test reports, on dotnet-mini."""

from __future__ import annotations

import subprocess
from pathlib import Path

from aifp.adapters import detect
from aifp.adapters.aspnetcore import AspNetCoreAdapter, connection_name, migration_ids
from aifp.adapters.base import read_report, report_files, uses_database_service

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "dotnet-mini"
ADAPTER = AspNetCoreAdapter()
NS = "http://microsoft.com/schemas/VisualStudio/TeamTest/2010"


def _trx(results: str, definitions: str) -> bytes:
    # dotnet writes its TRX files with a byte order mark.
    return (
        '﻿<?xml version="1.0" encoding="utf-8"?>'
        f'<TestRun id="r" xmlns="{NS}"><Results>{results}</Results>'
        f"<TestDefinitions>{definitions}</TestDefinitions></TestRun>"
    ).encode()


def _definition(test_id: str, classname: str, name: str) -> str:
    return (
        f'<UnitTest name="{classname}.{name}" id="{test_id}">'
        f'<TestMethod codeBase="/workspace/x.dll" className="{classname}" name="{name}" />'
        "</UnitTest>"
    )


def test_a_web_project_at_the_root_is_aspnet_core(tmp_path: Path) -> None:
    assert detect(FIXTURE) is not None
    assert detect(FIXTURE).key == "aspnetcore"  # type: ignore[union-attr]
    (tmp_path / "Lib.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk" />', encoding="utf-8")
    assert not ADAPTER.detect(tmp_path)  # a class library is not a web backend
    assert not uses_database_service(ADAPTER)  # a SQLite file, never the PostgreSQL sidecar


def test_commands_pick_the_solution_or_the_project_in_the_sandbox() -> None:
    install = ADAPTER.install_cmd(FIXTURE)
    assert install is not None
    assert install[:2] == ["sh", "-c"]
    assert install[3:] == [
        "dotnet",
        "restore",
    ]
    build = ADAPTER.compile_cmd()
    assert build[3:] == ["dotnet", "build", "--no-restore", "-nologo", "-v", "quiet"]
    assert ADAPTER.prod_cmd(8123)[-6:] == [
        "--no-build",
        "-c",
        "Release",
        "--no-launch-profile",
        "--urls",
        "http://127.0.0.1:8123",
    ]
    tests = ADAPTER.test_cmd(Path(".aifp-junit-1.xml"))
    assert tests.framework == "vstest"
    assert tests.argv[-4:] == [
        "--results-directory",
        ".",
        "--logger",
        "trx;LogFilePrefix=.aifp-junit-1",
    ]
    assert ADAPTER.service_env(1, "prod")["ASPNETCORE_ENVIRONMENT"] == "Production"
    assert ADAPTER.has_tests(FIXTURE, "unit")
    assert not ADAPTER.has_tests(FIXTURE, "api")


def test_the_scripts_choose_what_the_sdk_would_refuse_to_guess(tmp_path: Path) -> None:
    """The fixed scripts, run by a real shell: the solution when there is one, else nothing;
    the project for `run` and `ef`."""
    shell = subprocess.run(["sh", "-c", "true"], capture_output=True, check=False)
    if shell.returncode != 0:
        return  # no POSIX shell here; the docker test runs them in the image
    fake = tmp_path / "dotnet"
    fake.write_text('#!/bin/sh\necho "$@"\n', encoding="utf-8")
    fake.chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
    work = tmp_path / "app"
    work.mkdir()
    (work / "App.csproj").write_text("", encoding="utf-8")

    def run(argv: list[str]) -> str:
        done = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, check=False)
        return done.stdout.strip()

    if run(["sh", "-c", "command -v dotnet"]) != str(fake).replace("\\", "/"):
        return  # the shell cannot run the stand-in (Windows paths); the docker test covers it
    assert run(ADAPTER.compile_cmd()) == "build --no-restore -nologo -v quiet"
    (work / "app.sln").write_text("", encoding="utf-8")
    assert run(ADAPTER.compile_cmd()).startswith("build app.sln --no-restore")
    assert run(ADAPTER.dev_cmd(5000)).endswith("--project App.csproj")


def test_migrations_and_the_connection_string_the_code_reads(tmp_path: Path) -> None:
    assert migration_ids(FIXTURE) == ["20261118085713_Initial"]
    assert connection_name(FIXTURE) == "Default"  # GetConnectionString("Default") in Program.cs
    plan = ADAPTER.migration(FIXTURE)
    assert plan is not None
    assert plan.env_key == "CONNECTIONSTRINGS__DEFAULT"
    assert plan.tool == "ef-core"
    # The script's $0, then the whole command: `dotnet ef database update --project <it>`.
    assert plan.up[3:] == ["dotnet", "dotnet", "ef", "database", "update"]
    assert ADAPTER.dev_cmd(5000)[3:6] == ["dotnet", "dotnet", "run"]
    assert plan.down_one is not None
    assert plan.down_one[-1] == "0"
    assert plan.sqlite_url.format(name="x.sqlite3") == "Data Source=/workspace/x.sqlite3"
    # Two migrations: down one goes to the first.
    folder = tmp_path / "Migrations"
    folder.mkdir()
    for name in ("20240101000000_One", "20240202000000_Two"):
        (folder / f"{name}.cs").write_text("", encoding="utf-8")
        (folder / f"{name}.Designer.cs").write_text("", encoding="utf-8")
    (folder / "AppDbContextModelSnapshot.cs").write_text("", encoding="utf-8")
    (tmp_path / "Web.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web" />', encoding="utf-8"
    )
    (tmp_path / "appsettings.json").write_text(
        '{"ConnectionStrings": {"Shop": "Server=."}}', encoding="utf-8"
    )
    other = ADAPTER.migration(tmp_path)
    assert other is not None
    assert other.down_one is not None
    assert other.down_one[-1] == "20240101000000_One"
    assert other.env_key == "CONNECTIONSTRINGS__SHOP"  # from appsettings.json
    assert ADAPTER.migration(FIXTURE / "Models") is None


def test_a_trx_report_is_read_with_each_tests_file(tmp_path: Path) -> None:
    source = tmp_path / "tests" / "Shop.Tests"
    source.mkdir(parents=True)
    (source / "CartTests.cs").write_text("public class CartTests { }", encoding="utf-8")
    results = (
        '<UnitTestResult testId="a" testName="Shop.Tests.CartTests.Adds" outcome="Passed" '
        'duration="00:00:01.5000000" />'
        '<UnitTestResult testId="b" testName="Shop.Tests.CartTests.Totals" outcome="Failed" '
        'duration="00:00:00.0100000"><Output><ErrorInfo><Message>Assert.Equal() Failure'
        "</Message></ErrorInfo></Output></UnitTestResult>"
        '<UnitTestResult testId="c" testName="Shop.Tests.CartTests.Rounds(value: 1)" '
        'outcome="Passed" duration="00:00:00.0010000" />'
        '<UnitTestResult testId="c" testName="Shop.Tests.CartTests.Rounds(value: 2)" '
        'outcome="Passed" duration="00:00:00.0010000" />'
        '<UnitTestResult testId="d" testName="Shop.Tests.CartTests.Later" outcome="NotExecuted" />'
    )
    definitions = "".join(
        _definition(i, "Shop.Tests.CartTests", n)
        for i, n in (("a", "Adds"), ("b", "Totals"), ("c", "Rounds"), ("d", "Later"))
    )
    report_path = tmp_path / ".aifp-junit-7.xml"
    # One file per test project, named after the report path; one from another run is ignored.
    (tmp_path / ".aifp-junit-7_net8.0_20261118090048.trx").write_bytes(_trx(results, definitions))
    second = '<UnitTestResult testId="e" testName="Api.Tests.HealthTests.Ok" outcome="Passed" />'
    (tmp_path / ".aifp-junit-7_net8.0_20261118090049.trx").write_bytes(
        _trx(second, _definition("e", "Api.Tests.HealthTests", "Ok"))
    )
    (tmp_path / ".aifp-junit-8_net8.0_1.trx").write_bytes(_trx(second, ""))
    report = read_report(report_path, tmp_path)
    assert report is not None
    assert (report.total, report.passed, report.failed, report.skipped) == (6, 4, 1, 1)
    by_id = {c.test_id: c for c in report.cases}
    assert set(by_id) == {
        "Shop.Tests.CartTests::Adds",
        "Shop.Tests.CartTests::Totals",
        "Shop.Tests.CartTests::Rounds(value: 1)",
        "Shop.Tests.CartTests::Rounds(value: 2)",
        "Shop.Tests.CartTests::Later",
        "Api.Tests.HealthTests::Ok",
    }
    failed = by_id["Shop.Tests.CartTests::Totals"]
    assert failed.failure_message == "Assert.Equal() Failure"
    assert failed.file_path == "tests/Shop.Tests/CartTests.cs"
    assert by_id["Shop.Tests.CartTests::Adds"].duration_ms == 1500
    assert by_id["Api.Tests.HealthTests::Ok"].file_path is None  # no such class in the tree
    assert [p.name for p in report_files(report_path)] == [
        ".aifp-junit-7_net8.0_20261118090048.trx",
        ".aifp-junit-7_net8.0_20261118090049.trx",
    ]
    assert read_report(tmp_path / ".aifp-junit-9.xml") is None


def test_junit_reports_read_as_before(tmp_path: Path) -> None:
    report_path = tmp_path / "r.xml"
    report_path.write_text(
        '<testsuite><testcase classname="tests.test_a" name="test_x" time="0.25"/>'
        '<testcase classname="tests.test_a" name="test_y"><failure message="boom"/></testcase>'
        "</testsuite>",
        encoding="utf-8",
    )
    report = read_report(report_path)
    assert report is not None
    assert (report.total, report.failed, report.duration_ms) == (2, 1, 250)
    assert report_files(report_path) == [report_path]
