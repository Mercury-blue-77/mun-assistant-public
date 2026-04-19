import crypto from "node:crypto";

import { pool } from "./db.js";

export type InviteRecord = {
  id: string;
  email: string;
  role: string;
  invited_by_user_id: string | null;
  invited_by_email: string | null;
  expires_at: Date;
  accepted_at: Date | null;
  created_at: Date;
};

function hashToken(token: string): string {
  return crypto.createHash("sha256").update(token, "utf-8").digest("hex");
}

export async function createInvite(input: {
  email: string;
  role: string;
  invitedByUserId: string;
  invitedByEmail: string;
  expiresAt: Date;
}): Promise<{ invite: InviteRecord; token: string }> {
  const token = crypto.randomBytes(32).toString("base64url");
  const id = crypto.randomUUID();
  const result = await pool.query<InviteRecord>(
    `
      INSERT INTO auth_invites (
        id,
        token_hash,
        email,
        role,
        invited_by_user_id,
        invited_by_email,
        expires_at
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7)
      RETURNING id, email, role, invited_by_user_id, invited_by_email, expires_at, accepted_at, created_at
    `,
    [
      id,
      hashToken(token),
      input.email.toLowerCase(),
      input.role,
      input.invitedByUserId,
      input.invitedByEmail,
      input.expiresAt
    ]
  );

  return { invite: result.rows[0], token };
}

export async function getInviteByToken(token: string): Promise<InviteRecord | null> {
  const result = await pool.query<InviteRecord>(
    `
      SELECT id, email, role, invited_by_user_id, invited_by_email, expires_at, accepted_at, created_at
      FROM auth_invites
      WHERE token_hash = $1
      LIMIT 1
    `,
    [hashToken(token)]
  );
  return result.rows[0] ?? null;
}

export async function markInviteAccepted(inviteId: string): Promise<void> {
  await pool.query(
    `
      UPDATE auth_invites
      SET accepted_at = NOW()
      WHERE id = $1
    `,
    [inviteId]
  );
}
