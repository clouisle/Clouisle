"""Install transactional wakeups for conversation and run changes."""

from tortoise import Tortoise


async def migrate_conversation_feed() -> None:
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect != "postgres":
        return
    await connection.execute_script("""
        CREATE OR REPLACE FUNCTION clouisle_conversation_feed_notify()
        RETURNS trigger AS $$
        DECLARE
            row_data jsonb;
            prior_data jsonb;
            next_scope text;
            prior_scope text;
        BEGIN
            IF TG_OP <> 'DELETE' THEN
                row_data := to_jsonb(NEW);
                next_scope := (row_data->>'user_id') || ':' || (row_data->>'agent_id');
            END IF;
            IF TG_OP <> 'INSERT' THEN
                prior_data := to_jsonb(OLD);
                prior_scope := (prior_data->>'user_id') || ':' || (prior_data->>'agent_id');
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF TG_TABLE_NAME = 'agent_runs' AND
                    row_data->>'status' IS NOT DISTINCT FROM prior_data->>'status' AND
                    row_data->>'conversation_id' IS NOT DISTINCT FROM prior_data->>'conversation_id' AND
                    next_scope IS NOT DISTINCT FROM prior_scope THEN
                    RETURN NEW;
                END IF;
                IF TG_TABLE_NAME = 'conversations' AND
                    row_data->>'title' IS NOT DISTINCT FROM prior_data->>'title' AND
                    row_data->>'updated_at' IS NOT DISTINCT FROM prior_data->>'updated_at' AND
                    row_data->>'api_key_id' IS NOT DISTINCT FROM prior_data->>'api_key_id' AND
                    row_data->>'api_key_origin_unknown' IS NOT DISTINCT FROM prior_data->>'api_key_origin_unknown' AND
                    next_scope IS NOT DISTINCT FROM prior_scope THEN
                    RETURN NEW;
                END IF;
            END IF;
            IF next_scope IS NOT NULL THEN
                PERFORM pg_notify('clouisle_chat_feed', next_scope || ':' || TG_TABLE_NAME);
            END IF;
            IF prior_scope IS NOT NULL AND prior_scope IS DISTINCT FROM next_scope THEN
                PERFORM pg_notify('clouisle_chat_feed', prior_scope || ':' || TG_TABLE_NAME);
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        DROP TRIGGER IF EXISTS clouisle_conversation_feed ON conversations;
        CREATE TRIGGER clouisle_conversation_feed
          AFTER INSERT OR UPDATE OR DELETE ON conversations
          FOR EACH ROW EXECUTE FUNCTION clouisle_conversation_feed_notify();
        DROP TRIGGER IF EXISTS clouisle_agent_run_feed ON agent_runs;
        CREATE TRIGGER clouisle_agent_run_feed
          AFTER INSERT OR UPDATE OR DELETE ON agent_runs
          FOR EACH ROW EXECUTE FUNCTION clouisle_conversation_feed_notify();

        CREATE INDEX IF NOT EXISTS idx_agent_runs_platform_active_feed
          ON agent_runs (agent_id, user_id, status, submitted_at DESC)
          WHERE api_key_id IS NULL;
    """)
