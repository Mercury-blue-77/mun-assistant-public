import { hash, verify, type Options } from "@node-rs/argon2";
import { betterAuth } from "better-auth";
import { APIError, createAuthMiddleware } from "better-auth/api";
import { admin } from "better-auth/plugins/admin";
import { jwt } from "better-auth/plugins/jwt";

import { settings } from "./config.js";
import { pool } from "./db.js";

const argon2Options: Options = {
  memoryCost: 65536,
  timeCost: 3,
  parallelism: 4,
  outputLen: 32,
  algorithm: 2
};

export const auth = betterAuth({
  appName: "MUN AI Session Assistant",
  baseURL: settings.betterAuthUrl,
  basePath: settings.betterAuthBasePath,
  secret: settings.betterAuthSecret,
  database: pool,
  trustedOrigins: settings.trustedOrigins,
  emailAndPassword: {
    enabled: true,
    requireEmailVerification: false,
    minPasswordLength: 12,
    maxPasswordLength: 256,
    password: {
      hash: (password) => hash(password, argon2Options),
      verify: ({ password, hash: storedHash }) => verify(storedHash, password, argon2Options)
    }
  },
  session: {
    expiresIn: 60 * 60 * 24 * 7,
    updateAge: 60 * 60 * 6,
    storeSessionInDatabase: true,
    cookieCache: {
      enabled: true,
      maxAge: 60 * 5,
      strategy: "jwe"
    }
  },
  advanced: {
    useSecureCookies: settings.useSecureCookies,
    cookiePrefix: settings.cookiePrefix
  },
  rateLimit: {
    enabled: true,
    window: 60,
    max: 10
  },
  user: {
    changeEmail: {
      enabled: false
    },
    deleteUser: {
      enabled: false
    }
  },
  hooks: {
    before: createAuthMiddleware(async (ctx) => {
      if (ctx.path !== "/sign-up/email") {
        return;
      }

      if (settings.signupMode === "self_signup") {
        return;
      }

      throw new APIError("FORBIDDEN", {
        message:
          settings.signupMode === "invite_only"
            ? "Public sign-up is disabled. Use a valid invitation."
            : "Sign-up is disabled."
      });
    })
  },
  plugins: [
    admin({
      defaultRole: "user",
      adminRoles: ["admin"]
    }),
    jwt({
      jwks: {
        rotationInterval: 60 * 60 * 24 * 30,
        gracePeriod: 60 * 60 * 24 * 30
      },
      jwt: {
        issuer: settings.jwtIssuer,
        audience: settings.jwtAudience,
        expiresIn: settings.jwtExpiresIn,
        definePayload: ({ user }) => ({
          id: user.id,
          email: user.email,
          role:
            typeof (user as unknown as { role?: unknown }).role === "string"
              ? (user as unknown as { role: string }).role
              : "user"
        })
      }
    })
  ]
});
