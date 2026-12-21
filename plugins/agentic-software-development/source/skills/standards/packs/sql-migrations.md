---
pack: sql-migrations
summary: Generated SQL migrations, backfills and destructive schema changes across deploys.
detect:
  - package.json :: "(drizzle-kit|prisma|knex|typeorm|sequelize|sequelize-cli|node-pg-migrate|db-migrate|umzug|@mikro-orm/migrations)"\s*:
  - pyproject.toml :: (^|["'\s,\[])(alembic|django|yoyo-migrations|flask-migrate)\b
  - requirements*.txt :: (?im)^\s*(alembic|django|yoyo-migrations|flask-migrate)\b
  - Cargo.toml :: (?m)^\s*(sqlx|diesel|diesel_migrations|refinery|sea-orm-migration)\s*=
  - go.mod :: (github\.com/pressly/goose|github\.com/golang-migrate/migrate|github\.com/amacneil/dbmate|ariga\.io/atlas)
  - *.csproj :: Include="(Microsoft\.EntityFrameworkCore\.Design|Microsoft\.EntityFrameworkCore\.Tools|FluentMigrator|dbup)[\w.-]*"
  - Directory.Packages.props :: Include="(Microsoft\.EntityFrameworkCore\.Design|FluentMigrator|dbup)[\w.-]*"
  - pom.xml :: (flyway|liquibase)
  - build.gradle* :: (flyway|liquibase)
  - Gemfile :: (?m)^\s*gem\s+["'](rails|activerecord|sequel)["']
diff:
  - "**/migrations/**"
  - "**/Migrations/**"
  - "**/migrate/**"
  - "**/drizzle/**"
  - "**/prisma/**"
  - "**/alembic/**"
  - "**/*.sql"
  - "**/schema.*"
roles: [implementer, plan, integration-test-author, reviewer:architecture, reviewer:correctness, reviewer:security]
---

# SQL migrations

- **SQLMIG 1.** Change the schema source, then let the migration tool generate the migration. Read the generated SQL before you commit it: look for drops, table rewrites and long locks that you did not intend.
- **SQLMIG 2.** Do not hand-edit generated snapshots, journals or checksums, and do not rename generated migration files. The tool owns them, and a hand edit breaks the chain silently.
- **SQLMIG 3.** Write SQL by hand only for a backfill, a data migration or a step the tool cannot infer. Create it through the tool's custom-migration command, and start each hand-written block with a comment that says why.
- **SQLMIG 4.** Make a backfill safe to run again. Update in batches on a large table, so one statement does not lock the table for the full run.
- **SQLMIG 5.** Add a required column in three steps: add it nullable; backfill it while the code writes it; set NOT NULL in a later migration. Tighten a new constraint the same way, after the data obeys it.
- **SQLMIG 6.** A migration applies before the new code is live, and the old code still runs against the same database. Every migration must work with the code version that is live now.
- **SQLMIG 7.** A drop, a rename, a narrower type or a tighter constraint is a destructive change. Ship it in four stages, across separate deploys: prepare, prove, drain, remove.
- **SQLMIG 8.** Prepare: add the replacement storage, and remove every read and write of the old shape. Include implicit whole-row selects and returning clauses. Removing a field from the domain model does not remove them.
- **SQLMIG 9.** Prove: run the prepared code's tests against a disposable database with the destructive change already applied. Cover every loader and background writer of the table. Do not ship the destructive migration in this change.
- **SQLMIG 10.** Drain: deploy the prepared code, then wait until no older version can run. Include the rollback or skew window, queued jobs and long-running workflows. More deploys are not evidence of this.
- **SQLMIG 11.** Remove: generate the destructive migration in a later change. Its description cites the proof results and the drain evidence.
- **SQLMIG 12.** Do a rename on a live table as add, write both, backfill, move the reads, then drop the old column under SQLMIG 7.
- **SQLMIG 13.** When the base branch gets new migrations, discard your branch's generated migrations after the rebase and generate them again. Do not merge two generated histories. A clean text merge does not prove a correct chain.
- **SQLMIG 14.** Do not edit a migration that ran in a shared environment. Write a new migration that corrects it.
- **SQLMIG 15.** Tests create their database by replaying the committed migrations in order. Do not create the test schema with a schema push or a create-all call: tests must use the path that production uses.
- **SQLMIG 16.** CI fails when the schema source and the committed migrations disagree, or when two migrations collide in the history.
- **SQLMIG 17.** When a reader of stored data changes format, test old-format and new-format fixtures for the same result. Include partial data, and assert each intended difference explicitly.
- **SQLMIG 18.** Run migrations on a direct database connection, not a transaction-mode pool, when the tool uses session locks.
- **SQLMIG 19.** An agent does not write to production data. It gives a migration for review, or the exact statement for a person to run.
- **SQLMIG 20.** A script that runs a one-off data migration is temporary. Delete it after it ran in production; keep the migration, because it is history.
