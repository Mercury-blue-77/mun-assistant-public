import { auth } from "./auth.js";
import { settings } from "./config.js";
import { pool } from "./db.js";

type UserRow = {
  id: string;
  email: string;
  role: string | null;
};

function hasAdminRole(role: string | null): boolean {
  return (role ?? "")
    .split(",")
    .map((item) => item.trim())
    .includes("admin");
}

export async function ensureBootstrapAdmin(): Promise<void> {
  const email = settings.bootstrapAdmin.email.trim().toLowerCase();
  const password = settings.bootstrapAdmin.password;

  if (!email || !password) {
    return;
  }

  const result = await pool.query<UserRow>(
    `SELECT id, email, role FROM "user" WHERE LOWER(email) = LOWER($1) LIMIT 1`,
    [email]
  );
  const existingUser = result.rows[0];

  if (!existingUser) {
    await auth.api.createUser({
      body: {
        email,
        password,
        name: settings.bootstrapAdmin.name,
        role: "admin"
      }
    });
    return;
  }

  if (!hasAdminRole(existingUser.role)) {
    await pool.query(`UPDATE "user" SET role = 'admin' WHERE id = $1`, [existingUser.id]);
  }
}
