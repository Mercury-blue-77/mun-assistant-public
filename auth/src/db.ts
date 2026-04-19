import { Pool } from "pg";

import { settings } from "./config.js";

export const pool = new Pool({
  connectionString: settings.postgresDsn,
  max: 10,
  idleTimeoutMillis: 30000
});

export async function ensureInviteTable(): Promise<void> {
  await pool.query(`
    CREATE TABLE IF NOT EXISTS auth_invites (
      id TEXT PRIMARY KEY,
      token_hash TEXT NOT NULL UNIQUE,
      email TEXT NOT NULL,
      role TEXT NOT NULL DEFAULT 'user',
      invited_by_user_id TEXT,
      invited_by_email TEXT,
      expires_at TIMESTAMPTZ NOT NULL,
      accepted_at TIMESTAMPTZ,
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
  `);
  await pool.query(`
    CREATE INDEX IF NOT EXISTS auth_invites_email_idx
    ON auth_invites (LOWER(email));
  `);
}

export async function closePool(): Promise<void> {
  await pool.end();
}
