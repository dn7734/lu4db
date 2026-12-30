"""Initial v2 relational schema + PostgreSQL 17 triggers, pg_trgm, partial indexes & RLS."""

from alembic import op
import sqlalchemy as sa

from app.db.models import Base

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    if bind.dialect.name == "postgresql":
        # Fuzzy trigram search (UA + EN + OCR typo tolerance)
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
        op.execute("CREATE INDEX IF NOT EXISTS idx_pg_catalog_trgm ON catalog_items USING gin (name_norm gin_trgm_ops);")
        op.execute("CREATE INDEX IF NOT EXISTS idx_pg_mobs_trgm ON mobs USING gin (name_norm gin_trgm_ops);")
        op.execute("CREATE INDEX IF NOT EXISTS idx_pg_quests_trgm ON quests USING gin (lower(name) gin_trgm_ops);")

        # Upsert uniqueness per active seller + variant + side
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_pg_market_active_seller "
            "ON market_lots (base_item_norm, variant_key, side, seller_norm) "
            "WHERE deleted_at IS NULL;"
        )
        # High-selectivity partial indexes for 72h active signals & live crystal buy orders
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_pg_market_active_signals "
            "ON market_lots (observed_at DESC, base_item_norm, variant_key, side) "
            "INCLUDE (price, qty, seller, crystals, crystal_grade, city) "
            "WHERE deleted_at IS NULL AND backend_price_flag = 'ok' AND is_broken = FALSE;"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_pg_market_live_crystal_buys "
            "ON market_lots (base_item_norm, observed_at DESC, price DESC) "
            "INCLUDE (qty, seller) "
            "WHERE deleted_at IS NULL AND side = 'buy' AND variant_key = 'base' "
            "AND backend_price_flag = 'ok' AND is_crystal_item = TRUE;"
        )

        # Atomic 20-lot cap per (item, variant, side) WITHOUT age auto-deletion
        op.execute(
            """
            CREATE OR REPLACE FUNCTION fn_enforce_20_lot_cap() RETURNS trigger AS $$
            BEGIN
                PERFORM pg_advisory_xact_lock(
                    hashtext(NEW.base_item_norm || '|' || NEW.variant_key || '|' || NEW.side)
                );
                DELETE FROM market_lots
                WHERE id IN (
                    SELECT id FROM (
                        SELECT id,
                               ROW_NUMBER() OVER (ORDER BY observed_at DESC, id DESC) AS rn
                        FROM market_lots
                        WHERE base_item_norm = NEW.base_item_norm
                          AND variant_key = NEW.variant_key
                          AND side = NEW.side
                          AND deleted_at IS NULL
                    ) ranked
                    WHERE rn > 20
                );
                RETURN NULL;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            """
            DROP TRIGGER IF EXISTS trg_enforce_20_lot_cap ON market_lots;
            CREATE TRIGGER trg_enforce_20_lot_cap
            AFTER INSERT ON market_lots
            FOR EACH ROW
            EXECUTE FUNCTION fn_enforce_20_lot_cap();
            """
        )

        # PostgreSQL Row-Level Security (RLS) on all personal user_* tables
        for tbl in (
            "user_settings",
            "user_watchlists",
            "user_price_corridors",
            "user_quest_progress",
            "user_clan_basket",
            "user_farm_sessions",
            "user_signal_history",
            "user_tavern_task_prefs",
        ):
            op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
            op.execute(
                f"DROP POLICY IF EXISTS {tbl}_owner_isolation ON {tbl}; "
                f"CREATE POLICY {tbl}_owner_isolation ON {tbl} "
                f"USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')) "
                f"WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), ''));"
            )
    else:
        # SQLite partial unique index enforcing clean active-seller upsert
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_sqlite_market_active_seller "
            "ON market_lots (base_item_norm, variant_key, side, seller_norm) "
            "WHERE deleted_at IS NULL;"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_enforce_20_lot_cap ON market_lots;")
        op.execute("DROP FUNCTION IF EXISTS fn_enforce_20_lot_cap();")
    Base.metadata.drop_all(bind=bind)
