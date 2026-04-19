import express, { type Request, type Response } from "express";
import cors from "cors";
import { APIError, isAPIError } from "better-auth/api";
import { fromNodeHeaders, toNodeHandler } from "better-auth/node";
import { z } from "zod";

import { auth } from "./auth.js";
import { ensureBootstrapAdmin } from "./bootstrap.js";
import { settings } from "./config.js";
import { closePool, ensureInviteTable } from "./db.js";
import { createInvite, getInviteByToken, markInviteAccepted } from "./invite-store.js";

const app = express();
const appPrefix = `${settings.betterAuthBasePath}/app`;

const signInSchema = z.object({
  email: z.string().email(),
  password: z.string().min(1)
});

const registerSchema = z.object({
  name: z.string().trim().min(1).max(120),
  email: z.string().email(),
  password: z.string().min(12).max(256)
});

const invitationSchema = z.object({
  email: z.string().email(),
  role: z.enum(["user", "admin"]).default("user")
});

const acceptInvitationSchema = registerSchema.extend({
  token: z.string().min(32)
});
const deleteUserParamsSchema = z.object({
  userId: z.string().min(1)
});

function setNoStore(res: Response): void {
  res.setHeader("Cache-Control", "no-store");
}

function setCookies(res: Response, headers: Headers): void {
  const setCookie = headers.getSetCookie?.() ?? [];
  if (setCookie.length > 0) {
    res.setHeader("Set-Cookie", setCookie);
  }
}

function splitRoles(role: unknown): string[] {
  if (typeof role !== "string") {
    return [];
  }
  return role
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

async function getSessionFromRequest(req: Request) {
  return auth.api.getSession({
    headers: fromNodeHeaders(req.headers)
  });
}

async function requireSession(req: Request, res: Response) {
  const session = await getSessionFromRequest(req);
  if (!session) {
    res.status(401).json({ error: "Authentication required." });
    return null;
  }
  return session;
}

async function requireAdmin(req: Request, res: Response) {
  const session = await requireSession(req, res);
  if (!session) {
    return null;
  }
  if (!splitRoles((session.user as { role?: unknown }).role).includes("admin")) {
    res.status(403).json({ error: "Admin role required." });
    return null;
  }
  return session;
}

function resolveAcceptUrl(token: string): string | null {
  if (!settings.frontendPublicUrl) {
    return null;
  }
  return `${settings.frontendPublicUrl}/?invite=${encodeURIComponent(token)}`;
}

function handleApiError(error: unknown, res: Response): void {
  if (isAPIError(error)) {
    res.status(error.statusCode).json({ error: error.message });
    return;
  }
  if (error instanceof z.ZodError) {
    res.status(400).json({ error: error.issues[0]?.message ?? "Invalid request." });
    return;
  }
  console.error(error);
  res.status(500).json({ error: "Internal server error." });
}

app.use(
  cors({
    origin(origin, callback) {
      if (!origin || settings.trustedOrigins.length === 0 || settings.trustedOrigins.includes(origin)) {
        callback(null, true);
        return;
      }
      callback(new Error("Origin not allowed by CORS."));
    },
    credentials: true
  })
);

app.get("/healthz", (_req, res) => {
  res.json({ status: "ok" });
});

app.use(`${appPrefix}`, express.json());

app.get(`${appPrefix}/session`, async (req, res) => {
  try {
    setNoStore(res);
    const { headers, response } = await auth.api.getSession({
      headers: fromNodeHeaders(req.headers),
      returnHeaders: true
    });
    setCookies(res, headers);

    const session = response ?? null;
    const token = headers.get("set-auth-jwt");
    res.json({
      session,
      token,
      signupMode: settings.signupMode
    });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.post(`${appPrefix}/sign-in`, async (req, res) => {
  try {
    const body = signInSchema.parse(req.body);
    const { headers } = await auth.api.signInEmail({
      headers: fromNodeHeaders(req.headers),
      body,
      returnHeaders: true
    });
    setNoStore(res);
    setCookies(res, headers);
    res.json({ ok: true });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.post(`${appPrefix}/sign-out`, async (req, res) => {
  try {
    const { headers } = await auth.api.signOut({
      headers: fromNodeHeaders(req.headers),
      returnHeaders: true
    });
    setNoStore(res);
    setCookies(res, headers);
    res.json({ ok: true });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.post(`${appPrefix}/register`, async (req, res) => {
  try {
    if (settings.signupMode !== "self_signup") {
      throw new APIError("FORBIDDEN", {
        message: "Public sign-up is disabled."
      });
    }

    const body = registerSchema.parse(req.body);
    const { headers } = await auth.api.signUpEmail({
      headers: fromNodeHeaders(req.headers),
      body,
      returnHeaders: true
    });
    setNoStore(res);
    setCookies(res, headers);
    res.json({ ok: true });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.post(`${appPrefix}/invitations`, async (req, res) => {
  try {
    if (settings.signupMode !== "invite_only") {
      throw new APIError("BAD_REQUEST", {
        message: "Invitations are only available in invite-only mode."
      });
    }

    const session = await requireAdmin(req, res);
    if (!session) {
      return;
    }

    const body = invitationSchema.parse(req.body);
    const expiresAt = new Date(Date.now() + settings.inviteTtlHours * 60 * 60 * 1000);
    const { invite, token } = await createInvite({
      email: body.email,
      role: body.role,
      invitedByUserId: session.user.id,
      invitedByEmail: session.user.email,
      expiresAt
    });

    res.status(201).json({
      invite: {
        email: invite.email,
        role: invite.role,
        expiresAt: invite.expires_at.toISOString(),
        acceptUrl: resolveAcceptUrl(token),
        token
      }
    });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.get(`${appPrefix}/invitations/:token`, async (req, res) => {
  try {
    const invite = await getInviteByToken(req.params.token);
    if (!invite || invite.accepted_at || invite.expires_at.getTime() <= Date.now()) {
      res.status(404).json({ error: "Invitation is invalid or expired." });
      return;
    }
    res.json({
      invite: {
        email: invite.email,
        role: invite.role,
        expiresAt: invite.expires_at.toISOString()
      }
    });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.post(`${appPrefix}/accept-invitation`, async (req, res) => {
  try {
    if (settings.signupMode !== "invite_only") {
      throw new APIError("FORBIDDEN", {
        message: "Invitation-based sign-up is disabled."
      });
    }

    const body = acceptInvitationSchema.parse(req.body);
    const invite = await getInviteByToken(body.token);
    if (!invite || invite.accepted_at || invite.expires_at.getTime() <= Date.now()) {
      res.status(400).json({ error: "Invitation is invalid or expired." });
      return;
    }

    if (invite.email.toLowerCase() !== body.email.toLowerCase()) {
      res.status(400).json({ error: "Invitation email does not match." });
      return;
    }

    await auth.api.createUser({
      body: {
        email: body.email,
        password: body.password,
        name: body.name,
        role: invite.role === "admin" ? "admin" : "user"
      }
    });

    const { headers } = await auth.api.signInEmail({
      headers: fromNodeHeaders(req.headers),
      body: {
        email: body.email,
        password: body.password
      },
      returnHeaders: true
    });

    await markInviteAccepted(invite.id);
    setNoStore(res);
    setCookies(res, headers);
    res.status(201).json({ ok: true });
  } catch (error) {
    handleApiError(error, res);
  }
});

app.get(`${appPrefix}/admin/users`, async (req, res) => {
  try {
    const session = await requireAdmin(req, res);
    if (!session) {
      return;
    }

    const payload = await auth.api.listUsers({
      headers: fromNodeHeaders(req.headers),
      query: {
        limit: 200,
        sortBy: "createdAt",
        sortDirection: "desc"
      }
    });

    res.json(payload);
  } catch (error) {
    handleApiError(error, res);
  }
});

app.delete(`${appPrefix}/admin/users/:userId`, async (req, res) => {
  try {
    const session = await requireAdmin(req, res);
    if (!session) {
      return;
    }

    const { userId } = deleteUserParamsSchema.parse(req.params);
    if (userId === session.user.id) {
      res.status(400).json({ error: "You cannot delete your own active admin account." });
      return;
    }

    const payload = await auth.api.removeUser({
      headers: fromNodeHeaders(req.headers),
      body: { userId }
    });

    res.json(payload);
  } catch (error) {
    handleApiError(error, res);
  }
});

app.all(`${settings.betterAuthBasePath}`, toNodeHandler(auth));
app.all(`${settings.betterAuthBasePath}/*splat`, toNodeHandler(auth));

async function start(): Promise<void> {
  await ensureInviteTable();
  await ensureBootstrapAdmin();

  const server = app.listen(settings.port, () => {
    console.log(`Auth service listening on ${settings.port}`);
  });

  const shutdown = async () => {
    server.close(async () => {
      await closePool();
      process.exit(0);
    });
  };

  process.on("SIGINT", () => {
    void shutdown();
  });
  process.on("SIGTERM", () => {
    void shutdown();
  });
}

void start();
