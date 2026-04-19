import path from "node:path";
import { fileURLToPath } from "node:url";

import dotenv from "dotenv";
import { z } from "zod";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, "..", "..");

dotenv.config({ path: path.join(projectRoot, ".env") });

const signupModeSchema = z.enum(["self_signup", "invite_only", "disabled"]);

const envSchema = z.object({
  NODE_ENV: z.string().default("development"),
  AUTH_PORT: z.coerce.number().int().positive().default(3000),
  BETTER_AUTH_SECRET: z.string().min(32),
  BETTER_AUTH_URL: z.string().url(),
  BETTER_AUTH_BASE_PATH: z.string().default("/auth"),
  AUTH_COOKIE_PREFIX: z.string().default("mun-auth"),
  AUTH_TRUSTED_ORIGINS: z.string().default(""),
  AUTH_USE_SECURE_COOKIES: z.string().default("false"),
  AUTH_SIGNUP_MODE: signupModeSchema.default("invite_only"),
  AUTH_INVITE_TTL_HOURS: z.coerce.number().positive().default(168),
  AUTH_JWT_AUDIENCE: z.string().default("mun-assistant-api"),
  AUTH_JWT_EXPIRES_IN: z.coerce.number().positive().default(900),
  FRONTEND_PUBLIC_URL: z.string().optional(),
  AUTH_BOOTSTRAP_ADMIN_EMAIL: z.string().email().optional(),
  AUTH_BOOTSTRAP_ADMIN_PASSWORD: z.string().optional(),
  AUTH_BOOTSTRAP_ADMIN_NAME: z.string().default("Admin"),
  POSTGRES_DB: z.string().default("mun_assistant"),
  POSTGRES_USER: z.string().default("mun_assistant"),
  POSTGRES_PASSWORD: z.string().default("mun_assistant_password"),
  POSTGRES_HOST: z.string().default("postgres"),
  POSTGRES_PORT: z.coerce.number().int().positive().default(5432)
});

const rawEnv = envSchema.parse(process.env);

function parseCsv(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function parseBoolean(value: string): boolean {
  return ["1", "true", "yes", "on"].includes(value.trim().toLowerCase());
}

const trustedOrigins = parseCsv(rawEnv.AUTH_TRUSTED_ORIGINS);
const basePath = rawEnv.BETTER_AUTH_BASE_PATH.startsWith("/")
  ? rawEnv.BETTER_AUTH_BASE_PATH
  : `/${rawEnv.BETTER_AUTH_BASE_PATH}`;

export const settings = {
  nodeEnv: rawEnv.NODE_ENV,
  port: rawEnv.AUTH_PORT,
  betterAuthSecret: rawEnv.BETTER_AUTH_SECRET,
  betterAuthUrl: rawEnv.BETTER_AUTH_URL.replace(/\/+$/, ""),
  betterAuthBasePath: basePath.replace(/\/+$/, "") || "/auth",
  cookiePrefix: rawEnv.AUTH_COOKIE_PREFIX,
  trustedOrigins,
  useSecureCookies: parseBoolean(rawEnv.AUTH_USE_SECURE_COOKIES),
  signupMode: rawEnv.AUTH_SIGNUP_MODE,
  inviteTtlHours: rawEnv.AUTH_INVITE_TTL_HOURS,
  jwtAudience: rawEnv.AUTH_JWT_AUDIENCE,
  jwtExpiresIn: rawEnv.AUTH_JWT_EXPIRES_IN,
  jwtIssuer: rawEnv.BETTER_AUTH_URL.replace(/\/+$/, ""),
  frontendPublicUrl: rawEnv.FRONTEND_PUBLIC_URL?.replace(/\/+$/, "") || "",
  bootstrapAdmin: {
    email: rawEnv.AUTH_BOOTSTRAP_ADMIN_EMAIL ?? "",
    password: rawEnv.AUTH_BOOTSTRAP_ADMIN_PASSWORD ?? "",
    name: rawEnv.AUTH_BOOTSTRAP_ADMIN_NAME
  },
  postgresDsn: `postgresql://${rawEnv.POSTGRES_USER}:${rawEnv.POSTGRES_PASSWORD}@${rawEnv.POSTGRES_HOST}:${rawEnv.POSTGRES_PORT}/${rawEnv.POSTGRES_DB}`
} as const;

export type SignupMode = (typeof settings)["signupMode"];
