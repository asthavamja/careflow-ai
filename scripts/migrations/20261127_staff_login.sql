ALTER TABLE careflow.users
    ADD COLUMN IF NOT EXISTS username text,
    ADD COLUMN IF NOT EXISTS password_hash text;

CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_unique
    ON careflow.users (lower(username))
    WHERE username IS NOT NULL;

CREATE TABLE IF NOT EXISTS careflow.staff_sessions (
    token_hash text PRIMARY KEY,
    user_id integer NOT NULL REFERENCES careflow.users(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS staff_sessions_expires_at_idx
    ON careflow.staff_sessions (expires_at);

ALTER TABLE careflow.staff_sessions ENABLE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON careflow.staff_sessions TO careflow_app;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'careflow'
          AND tablename = 'staff_sessions'
          AND policyname = 'app_full_access'
    ) THEN
        EXECUTE 'CREATE POLICY app_full_access ON careflow.staff_sessions
            FOR ALL TO careflow_app
            USING (true)
            WITH CHECK (true)';
    END IF;
END;
$$;
