"""Spring Boot adapter (08 §E3, P5 slice 12): a Spring Boot application built with Maven,
imported as a migration's source.

- detect: a ``pom.xml`` that uses ``spring-boot-starter-web`` (Gradle builds are not run yet:
  the Gradle wrapper downloads its distribution from a host the egress allowlist leaves out);
- install: ``mvn -B -q -DskipTests package`` in the ``jdk21`` image through the egress proxy
  (the image's ``mvn`` writes Maven's proxy settings from ``HTTPS_PROXY``): every dependency and
  plugin is downloaded while the network is there, and the executable jar is built;
- compile: ``mvn -o compile``; tests: ``mvn -o test`` with Surefire's JUnit reports;
- start: the packaged jar (``target/*.jar``, not the ``-plain`` one) with ``java -jar`` on
  127.0.0.1; any answer below 500 at ``/`` means it is up (the root usually sits behind sign-in);
- database: ``SPRING_DATASOURCE_URL``/``USERNAME``/``PASSWORD``, which Spring Boot binds over the
  application's own settings; Flyway or Liquibase migrate at startup, so there is no separate
  migration command;
- route listing (15 §5.2): the jar started once on the migrated database with Spring MVC's
  handler mapping logging at TRACE, which prints every controller's mappings at startup; read by
  :func:`aifp.analysis.introspection.listed_routes`. It needs the database, so the runner lists
  after migrating (``introspect_with_database``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from aifp.adapters.base import Migration, SuiteKind, TestCommand

MAX_POM_BYTES = 1024 * 1024
# The packaged application: target/*.jar, without Spring Boot's "-plain" jar.
_JAR = 'jar=$(ls target/*.jar 2>/dev/null | grep -v -e "-plain\\.jar$" | head -n 1); ' + (
    '[ -n "$jar" ] || { echo "no packaged jar in target/ (mvn package)"; exit 1; }; '
)
_START = _JAR + 'exec java -jar "$jar" --server.port="$1" --server.address=127.0.0.1'
_LIST = _JAR + (
    'out="$1"; log=/tmp/aifp-spring-routes.log; '
    'java -jar "$jar" --server.port=0 --server.address=127.0.0.1 --spring.main.banner-mode=off '
    "--logging.level.org.springframework.web.servlet.mvc.method.annotation."
    'RequestMappingHandlerMapping=TRACE > "$log" 2>&1 & pid=$!; i=0; '
    'while [ $i -lt 360 ]; do grep -q "Started .* in .* seconds" "$log" && break; '
    "kill -0 $pid 2>/dev/null || break; sleep 0.5; i=$((i+1)); done; "
    "kill $pid 2>/dev/null; wait $pid 2>/dev/null; "
    'grep -q "Started " "$log" || { tail -n 40 "$log"; exit 1; }; cp "$log" "$out"'
)


def spring_web(root: Path) -> bool:
    pom = root / "pom.xml"
    try:
        if not pom.is_file() or pom.stat().st_size > MAX_POM_BYTES:
            return False
        return "spring-boot-starter-web" in pom.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


class SpringBootAdapter:
    key = "spring-boot"
    kind = "backend"
    image = "jdk21"
    health_path = "/"
    # The probe path may sit behind sign-in: any answer below 500 means the application is up.
    health_any_answer = True
    exec_commands = frozenset({"mvn", "java"})
    build_dir = "target"
    egress_profile = "maven"
    introspection_tool = "spring handler mappings"
    introspect_with_database = True

    def detect(self, root: Path) -> bool:
        return spring_web(root)

    def install_cmd(self, root: Path) -> list[str] | None:
        return ["mvn", "-B", "-q", "-DskipTests", "package"]

    def compile_cmd(self) -> list[str]:
        return ["mvn", "-B", "-q", "-o", "compile"]

    def build_cmd(self) -> list[str] | None:
        return None  # the install packaged it, with the network it needed

    def test_cmd(self, report_path: Path, scope: SuiteKind = "unit") -> TestCommand:
        argv = ["mvn", "-B", "-o", "test", f"-Dsurefire.reportsDirectory={report_path}"]
        return TestCommand(argv=argv, framework="junit", suite_kind=scope)

    def has_tests(self, root: Path, scope: SuiteKind) -> bool:
        return scope == "unit" and (root / "src" / "test").is_dir()

    def dev_cmd(self, port: int) -> list[str]:
        return self.prod_cmd(port)

    def prod_cmd(self, port: int) -> list[str]:
        return ["sh", "-c", _START, "spring-boot", str(port)]

    def service_env(self, port: int, mode: Literal["dev", "prod"]) -> dict[str, str]:
        return {}  # the port and address are command-line arguments

    def audit_cmd(self, root: Path) -> tuple[str, list[str]] | None:
        return None

    def migration(self, root: Path) -> Migration | None:
        return None  # Flyway and Liquibase run when the application starts

    def database_env(self, url: str) -> dict[str, str]:
        parts = urlsplit(url)
        return {
            "SPRING_DATASOURCE_URL": f"jdbc:postgresql://{parts.hostname}:{parts.port or 5432}"
            f"{parts.path}",
            "SPRING_DATASOURCE_USERNAME": unquote(parts.username or ""),
            "SPRING_DATASOURCE_PASSWORD": unquote(parts.password or ""),
        }

    def introspect_cmd(self, output: str) -> list[str]:
        return ["sh", "-c", _LIST, "spring-routes", output]
