"""What in a task's diff needs an approval (G-14): the detectors, on migrations and manifests as
agents write them, with the cases that must not ask."""

from __future__ import annotations

import json

from aifp.orchestrator.sensitive import (
    Change,
    Operation,
    breaking_version,
    dependencies,
    dependency_changes,
    destructive_operations,
    ecosystem_of,
    is_migration,
)

ALEMBIC = "backend/migrations/versions/0007_orders_cleanup.py"


def ops(found: list[Operation]) -> list[tuple[str, str, str | None]]:
    return [(o.table, o.operation, o.column) for o in found]


# --- which files are migrations ------------------------------------------------------------------


def test_migration_files_of_the_stacks_the_adapters_know() -> None:
    for path in (
        ALEMBIC,
        "alembic/versions/3f2a_add_users.py",
        "prisma/migrations/20261101120000_drop_legacy/migration.sql",
        "api/migrations/20261101_orders.js",
        "migrations/20261101_orders.ts",
        "database/migrations/2026_11_01_000000_drop_legacy_table.php",
        "src/Api/Migrations/20261101120000_DropLegacy.cs",
        "src/main/resources/db/migration/V7__drop_legacy.sql",
    ):
        assert is_migration(path), path
    for path in (
        "backend/app/models/order.py",
        "backend/migrations/env.py",
        "src/Api/Migrations/AppDbContextModelSnapshot.cs",
        "src/Api/Migrations/20261101120000_DropLegacy.Designer.cs",
        "src/main/resources/db/migration/U7__drop_legacy.sql",  # a Flyway undo script
        "docs/migrations.md",
    ):
        assert not is_migration(path), path
    assert destructive_operations("backend/app/cleanup.py", "op.drop_table('users')") == []


# --- Alembic -------------------------------------------------------------------------------------

ALEMBIC_DESTRUCTIVE = '''"""orders cleanup

Revision ID: 0007_orders_cleanup
Revises: 0006_orders
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_orders_cleanup"
down_revision = "0006_orders"


def upgrade() -> None:
    op.drop_column("orders", "legacy_reference")
    op.drop_table("order_notes")
    op.alter_column(
        "customers",
        "postcode",
        existing_type=sa.String(length=32),
        type_=sa.String(length=8),
    )
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.drop_column("fax")
        batch_op.add_column(sa.Column("email", sa.String(255)))
    op.add_column("orders", sa.Column("reference", sa.String(64)))
    op.execute("DELETE FROM sessions WHERE expires_at < now()")
    op.execute(
        sa.text(
            """
            TRUNCATE TABLE audit_buffer;
            ALTER TABLE public.payments DROP COLUMN IF EXISTS card_number, DROP COLUMN cvv;
            """
        )
    )


def downgrade() -> None:
    op.drop_column("orders", "reference")
    op.create_table("order_notes", sa.Column("id", sa.Integer, primary_key=True))
    op.add_column("orders", sa.Column("legacy_reference", sa.String(64)))
'''


def test_alembic_operations_and_raw_sql_that_destroy_data() -> None:
    assert ops(destructive_operations(ALEMBIC, ALEMBIC_DESTRUCTIVE)) == [
        ("audit_buffer", "truncate", None),
        ("customers", "alter_type", "postcode"),
        ("invoices", "drop_column", "fax"),
        ("order_notes", "drop_table", None),
        ("orders", "drop_column", "legacy_reference"),
        ("payments", "drop_column", "card_number"),
        ("payments", "drop_column", "cvv"),
        ("sessions", "delete", None),
    ]


def test_a_downgrades_drops_are_not_reported() -> None:
    additive = """
from alembic import op
import sqlalchemy as sa


def upgrade() -> None:
    op.create_table("tags", sa.Column("id", sa.Integer, primary_key=True))
    op.add_column("orders", sa.Column("tag_id", sa.Integer))
    op.create_index("ix_orders_tag", "orders", ["tag_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_tag", table_name="orders")
    op.drop_column("orders", "tag_id")
    op.drop_table("tags")
    op.execute("DELETE FROM alembic_seed")
"""
    assert destructive_operations(ALEMBIC, additive) == []
    # The way back first, the way forward second: still only the forward part counts.
    reordered = """
def downgrade() -> None:
    op.drop_table("tags")


def upgrade() -> None:
    op.drop_column("orders", "note")
"""
    assert ops(destructive_operations(ALEMBIC, reordered)) == [("orders", "drop_column", "note")]


def test_a_column_dropped_from_a_table_the_same_migration_creates_is_not_reported() -> None:
    rebuild = """
def upgrade() -> None:
    op.create_table(
        "orders_new",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("scratch", sa.Text),
    )
    op.execute("INSERT INTO orders_new (id) SELECT id FROM orders")
    op.drop_column("orders_new", "scratch")
    op.execute("CREATE TEMPORARY TABLE staging AS SELECT * FROM orders")
    op.execute("DELETE FROM staging WHERE id < 0")
    op.execute("DROP TABLE staging")
"""
    assert destructive_operations(ALEMBIC, rebuild) == []


def test_comments_docstrings_and_messages_are_not_operations() -> None:
    talk = '''"""Keeps the legacy table.

An earlier draft ran DROP TABLE legacy_orders and op.drop_table("legacy_orders"); this one
does not.
"""


def upgrade() -> None:
    # op.drop_table("legacy_orders")
    # op.execute("DELETE FROM legacy_orders")
    op.add_column("orders", sa.Column("note", sa.Text))  # was: op.drop_column("orders", "x")
    op.create_index("ix_orders_note", "orders", ["note"])
    log.info("nothing to DROP TABLE here; DELETE FROM is for another day")
    op.execute("COMMENT ON TABLE orders IS 'do not -- DROP TABLE orders'")
    op.execute("ALTER TABLE orders DROP CONSTRAINT ck_orders_total")
    op.execute("ALTER TABLE orders ALTER COLUMN total DROP DEFAULT, ALTER note DROP NOT NULL")
    op.execute("-- DROP TABLE orders\\nUPDATE orders SET note = ''")
'''
    assert destructive_operations(ALEMBIC, talk) == []


def test_a_type_change_is_reported_unless_it_is_a_known_widening() -> None:
    def changed(existing: str, new: str) -> list[tuple[str, str, str | None]]:
        text = (
            "def upgrade() -> None:\n"
            f'    op.alter_column("users", "name", existing_type={existing}, type_={new})\n'
        )
        return ops(destructive_operations(ALEMBIC, text))

    hit = [("users", "alter_type", "name")]
    assert changed("sa.String(length=255)", "sa.String(length=50)") == hit
    assert changed("sa.Text()", "sa.String(100)") == hit
    assert changed("sa.BigInteger()", "sa.Integer()") == hit
    assert changed("sa.String(20)", "sa.Integer()") == hit
    assert changed("sa.String(50)", "sa.String(255)") == []
    assert changed("sa.String(50)", "sa.Text()") == []
    assert changed("sa.Integer()", "sa.BigInteger()") == []
    # The old type is not named: not known to be safe.
    unknown = 'def upgrade() -> None:\n    op.alter_column("users", "name", type_=sa.String(10))\n'
    assert ops(destructive_operations(ALEMBIC, unknown)) == hit
    # Not a type change at all.
    nullable = 'def upgrade() -> None:\n    op.alter_column("users", "name", nullable=False)\n'
    assert destructive_operations(ALEMBIC, nullable) == []


def test_a_changed_migration_is_reported_for_what_it_did_not_have() -> None:
    before = 'def upgrade() -> None:\n    op.drop_column("orders", "a")\n'
    after = before + '    op.drop_column("orders", "b")\n'
    assert ops(destructive_operations(ALEMBIC, after, before)) == [("orders", "drop_column", "b")]
    assert destructive_operations(ALEMBIC, before, before) == []


# --- SQL migrations (Prisma, Flyway) -------------------------------------------------------------

PRISMA = "prisma/migrations/20261101120000_drop_legacy/migration.sql"


def test_prisma_migration_sql() -> None:
    sql = """/*
  Warnings:

  - You are about to drop the column `nickname` on the `User` table. All the data will be lost.
  - You are about to drop the `Draft` table. If the table is not empty, all the data will be lost.
*/
-- DropForeignKey
ALTER TABLE "Draft" DROP CONSTRAINT "Draft_authorId_fkey";

-- AlterTable
ALTER TABLE "User" DROP COLUMN "nickname",
ADD COLUMN     "displayName" TEXT;

-- AlterTable
ALTER TABLE "Post" ALTER COLUMN "views" SET DATA TYPE INTEGER;

-- DropTable
DROP TABLE "Draft";

-- CreateTable
CREATE TABLE "Tag" ("id" SERIAL NOT NULL, "tmp" TEXT, CONSTRAINT "Tag_pkey" PRIMARY KEY ("id"));
ALTER TABLE "Tag" DROP COLUMN "tmp";
"""
    assert ops(destructive_operations(PRISMA, sql)) == [
        ("Draft", "drop_table", None),
        ("Post", "alter_type", "views"),
        ("User", "drop_column", "nickname"),
    ]
    additive = 'CREATE TABLE "Tag" ("id" SERIAL NOT NULL);\nALTER TABLE "Post" ADD COLUMN "t" INT;'
    assert destructive_operations(PRISMA, additive) == []


def test_flyway_sql_with_mysql_spellings() -> None:
    sql = "ALTER TABLE `orders` MODIFY COLUMN `note` VARCHAR(20);\nTRUNCATE `audit`;"
    path = "src/main/resources/db/migration/V9__shrink.sql"
    assert ops(destructive_operations(path, sql)) == [
        ("audit", "truncate", None),
        ("orders", "alter_type", "note"),
    ]


# --- Knex, Laravel, EF Core ----------------------------------------------------------------------


def test_knex_migrations() -> None:
    js = """
// exports.up used to call knex.schema.dropTable('everything')
exports.up = async function (knex) {
  await knex.schema.alterTable('orders', (table) => {
    table.dropColumn('legacy_ref');
    table.dropColumns('a', 'b');
    table.string('reference');
  });
  await knex.schema.dropTableIfExists('order_notes');
  await knex('sessions').where('expires_at', '<', knex.fn.now()).del();
  await knex.raw('TRUNCATE TABLE audit_buffer');
  await knex.schema.createTable('scratch', (t) => { t.increments(); });
  await knex.schema.dropTable('scratch');
};

exports.down = async function (knex) {
  await knex.schema.alterTable('orders', (table) => {
    table.dropColumn('reference');
  });
  await knex.schema.dropTable('tags');
};
"""
    assert ops(destructive_operations("api/migrations/20261101_orders.js", js)) == [
        ("audit_buffer", "truncate", None),
        ("order_notes", "drop_table", None),
        ("orders", "drop_column", "a"),
        ("orders", "drop_column", "b"),
        ("orders", "drop_column", "legacy_ref"),
        ("sessions", "delete", None),
    ]
    additive = """
export async function up(knex) {
  await knex.schema.createTable('tags', (t) => { t.increments('id'); });
}
export async function down(knex) {
  await knex.schema.dropTable('tags');
}
"""
    assert destructive_operations("migrations/20261102_tags.ts", additive) == []


def test_laravel_migrations() -> None:
    php = """<?php

use Illuminate\\Database\\Migrations\\Migration;
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('users', function (Blueprint $table) {
            $table->dropColumn('nickname');
            $table->dropColumn(['fax', 'pager']);
            $table->string('display_name')->nullable();
        });
        Schema::dropIfExists('password_resets');
        DB::table('sessions')->where('last_activity', '<', 0)->delete();
        DB::statement('ALTER TABLE orders DROP COLUMN legacy_ref');
        // Schema::drop('users');
    }

    public function down(): void
    {
        Schema::table('users', function (Blueprint $table) {
            $table->dropColumn('display_name');
        });
        Schema::drop('tags');
    }
};
"""
    path = "database/migrations/2026_11_01_000000_cleanup_users.php"
    assert ops(destructive_operations(path, php)) == [
        ("orders", "drop_column", "legacy_ref"),
        ("password_resets", "drop_table", None),
        ("sessions", "delete", None),
        ("users", "drop_column", "fax"),
        ("users", "drop_column", "nickname"),
        ("users", "drop_column", "pager"),
    ]


def test_ef_core_migrations() -> None:
    cs = """
public partial class DropLegacy : Migration
{
    protected override void Up(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(
            name: "Nickname",
            table: "Users");
        migrationBuilder.DropTable(name: "Drafts");
        migrationBuilder.Sql("DELETE FROM AuditBuffer");
        migrationBuilder.AddColumn<string>(name: "DisplayName", table: "Users", nullable: true);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        migrationBuilder.DropColumn(name: "DisplayName", table: "Users");
        migrationBuilder.DropTable(name: "Tags");
    }
}
"""
    path = "src/Api/Migrations/20261101120000_DropLegacy.cs"
    assert ops(destructive_operations(path, cs)) == [
        ("AuditBuffer", "delete", None),
        ("Drafts", "drop_table", None),
        ("Users", "drop_column", "Nickname"),
    ]


def test_the_payload_of_an_operation() -> None:
    assert Operation("orders", "drop_column", "note").as_dict() == {
        "table": "orders",
        "operation": "drop_column",
        "column": "note",
    }
    assert Operation("orders", "drop_table").as_dict() == {
        "table": "orders",
        "operation": "drop_table",
    }


# --- dependency manifests ------------------------------------------------------------------------


def changes(found: list[Change]) -> list[tuple[str, str, str, str]]:
    return [(c.ecosystem, c.name, c.old, c.new) for c in found]


def package(deps: dict[str, str], dev: dict[str, str] | None = None) -> str:
    return json.dumps({"name": "app", "dependencies": deps, "devDependencies": dev or {}}, indent=2)


def test_manifests_and_their_ecosystems() -> None:
    assert ecosystem_of("frontend/package.json") == "npm"
    assert ecosystem_of("backend/requirements-dev.txt") == "pip"
    assert ecosystem_of("backend/requirements.txt") == "pip"
    assert ecosystem_of("backend/pyproject.toml") == "pip"
    assert ecosystem_of("composer.json") == "composer"
    assert ecosystem_of("src/Api/Api.csproj") == "nuget"
    assert ecosystem_of("frontend/package-lock.json") is None
    assert ecosystem_of("README.md") is None


def test_a_version_ranges_compatibility_line() -> None:
    assert breaking_version("^18.2.0") == (18, 0)
    assert breaking_version("~18.3") == (18, 0)
    assert breaking_version(">=2.1,<3") == (2, 0)
    assert breaking_version("==1.4.2") == (1, 0)
    assert breaking_version("v3") == (3, 0)
    assert breaking_version("^0.4.1") == (0, 4)  # below 1.0 a minor release may break
    assert breaking_version("0.x") == (0, 0)
    for unversioned in (
        "*",
        "latest",
        "workspace:*",
        "git+https://example.test/x.git#v2",
        "file:../local",
        "https://example.test/x-2.0.0.tgz",
        "./vendor/x",
    ):
        assert breaking_version(unversioned) is None, unversioned


def test_npm_major_bumps_and_what_is_not_one() -> None:
    before = package(
        {
            "react": "^18.2.0",
            "react-dom": "^18.2.0",
            "axios": "^1.6.0",
            "zod": "^0.3.1",
            "old": "1",
        },
        {"vite": "^5.0.0", "typescript": "~5.4.0"},
    )
    after = package(
        {
            "react": "^19.0.0",  # major
            "react-dom": "^18.3.1",  # minor
            "axios": "^1.7.2",  # minor
            "zod": "^0.4.0",  # 0.x minor: breaking
            "date-fns": "^4.1.0",  # new: not an upgrade
        },
        {"vite": "^7.0.0", "typescript": "~5.6.0"},
    )
    assert changes(dependency_changes("frontend/package.json", after, before)) == [
        ("npm", "react", "^18.2.0", "^19.0.0"),
        ("npm", "vite", "^5.0.0", "^7.0.0"),
        ("npm", "zod", "^0.3.1", "^0.4.0"),
    ]
    # A new manifest, an unchanged one and one that does not parse ask nothing.
    assert dependency_changes("frontend/package.json", after, None) == []
    assert dependency_changes("frontend/package.json", after, after) == []
    assert dependency_changes("frontend/package.json", "{ not json", before) == []
    # A major downgrade is a major change too; a move between sections at one major is not.
    assert changes(
        dependency_changes("package.json", package({"react": "^17.0.2"}), package({"react": "^18"}))
    ) == [("npm", "react", "^18", "^17.0.2")]
    moved = dependency_changes("package.json", package({}, {"axios": "^1.7.0"}), before)
    assert moved == []


def test_a_package_removed_since_the_last_version_and_added_again() -> None:
    validated = package({"left-pad": "^1.3.0", "axios": "^1.6.0"})
    base = package({"axios": "^1.6.0"})  # an earlier task of the run removed it
    now = package({"axios": "^1.6.0", "left-pad": "^1.3.0", "nanoid": "^5.0.0"})
    assert changes(dependency_changes("package.json", now, base, validated)) == [
        ("npm", "left-pad", "^1.3.0 (removed, added again)", "^1.3.0"),
    ]
    assert dependency_changes("package.json", now, base, None) == []  # no earlier version


def test_requirements_files() -> None:
    before = """# pinned
fastapi==0.115.0
SQLAlchemy[asyncio]>=2.0,<3
pydantic~=1.10
uvicorn[standard]==0.30.1  # server
-r base.txt
git+https://example.test/pkg.git@v1#egg=pkg
httpx==0.27.0 ; python_version >= "3.11"
"""
    after = """fastapi==0.116.1
sqlalchemy[asyncio]>=2.0,<3
pydantic~=2.7
uvicorn[standard]==0.30.6
httpx==1.0.0 ; python_version >= "3.11"
"""
    assert changes(dependency_changes("backend/requirements.txt", after, before)) == [
        ("pip", "fastapi", "==0.115.0", "==0.116.1"),
        ("pip", "httpx", "==0.27.0", "==1.0.0"),
        ("pip", "pydantic", "~=1.10", "~=2.7"),
    ]
    assert dependencies("requirements.txt", before)["sqlalchemy"] == ">=2.0,<3"


def test_pyproject_dependencies_pep_621_and_poetry() -> None:
    before = """
[project]
name = "app"
dependencies = ["fastapi>=0.115", "pydantic>=1.10,<2", "alembic>=1.13"]

[project.optional-dependencies]
dev = ["pytest>=7.4"]

[tool.poetry.dependencies]
python = "^3.12"
celery = "^4.4"
redis = { version = "^4.6", extras = ["hiredis"] }
"""
    after = (
        before.replace("pydantic>=1.10,<2", "pydantic>=2.7,<3")
        .replace("pytest>=7.4", "pytest>=8.2")
        .replace('celery = "^4.4"', 'celery = "^5.4"')
        .replace('"^4.6"', '"^4.7"')
        .replace('python = "^3.12"', 'python = "^4.0"')
    )
    assert changes(dependency_changes("backend/pyproject.toml", after, before)) == [
        ("pip", "celery", "^4.4", "^5.4"),
        ("pip", "pydantic", ">=1.10,<2", ">=2.7,<3"),
        ("pip", "pytest", ">=7.4", ">=8.2"),
    ]


def test_composer_and_csproj() -> None:
    before = json.dumps(
        {"require": {"php": "^8.2", "laravel/framework": "^10.0", "ext-json": "*"},
         "require-dev": {"phpunit/phpunit": "^10.5"}}
    )  # fmt: skip
    after = json.dumps(
        {"require": {"php": "^9.0", "laravel/framework": "^11.0", "ext-json": "*"},
         "require-dev": {"phpunit/phpunit": "^10.5.20"}}
    )  # fmt: skip
    assert changes(dependency_changes("composer.json", after, before)) == [
        ("composer", "laravel/framework", "^10.0", "^11.0"),  # php itself is the platform
    ]
    csproj = """<Project Sdk="Microsoft.NET.Sdk.Web">
  <ItemGroup>
    <PackageReference Include="Microsoft.EntityFrameworkCore" Version="8.0.4" />
    <PackageReference Include="Serilog" Version="3.1.1" />
    <PackageReference Include="Npgsql">
      <Version>8.0.3</Version>
    </PackageReference>
  </ItemGroup>
</Project>
"""
    bumped = csproj.replace('"8.0.4"', '"9.0.0"').replace('"3.1.1"', '"3.1.2"')
    bumped = bumped.replace("<Version>8.0.3", "<Version>9.0.1")
    assert changes(dependency_changes("src/Api/Api.csproj", bumped, csproj)) == [
        ("nuget", "Microsoft.EntityFrameworkCore", "8.0.4", "9.0.0"),
        ("nuget", "Npgsql", "8.0.3", "9.0.1"),
    ]


def test_the_payload_of_a_change() -> None:
    assert Change("npm", "react", "^18.2.0", "^19.0.0").as_dict() == {
        "ecosystem": "npm",
        "name": "react",
        "from": "^18.2.0",
        "to": "^19.0.0",
    }
