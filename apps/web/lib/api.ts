import type { EmailProof } from "@/components/EmailOtpFields";
import { clearOfflineUser } from "./offlineWildlife";
import { clearPushDevice } from "./device-state";
import { storeFormatting } from "./formatting";
import { emailSignInCopy } from "./strings/email-sign-in";
import { registrationCopy } from "./strings/registration";
import { formCopy } from "./strings/forms";
import { originatingForm } from "./form-submission";
import { actionFeedback } from "./action-feedback";
import { toast } from "sonner";
import { instantCopy } from "./strings/interactivity";
import { cachedRead, invalidateData } from "./data-cache";
// Same-origin requests keep session/CSRF cookies on the application domain.
export const API_URL = process.env.NEXT_PUBLIC_API_URL || "";

function readCookie(name: string) {
  if (typeof document === "undefined") return "";
  const row = document.cookie.split("; ").find((v) => v.startsWith(name + "="));
  return row ? decodeURIComponent(row.split("=").slice(1).join("=")) : "";
}
export function getActiveLodgeId() {
  return typeof window === "undefined"
    ? ""
    : localStorage.getItem("active_lodge_id") || "";
}
export function setActiveLodgeId(id: string) {
  if (id !== getActiveLodgeId()) {
    invalidateData();
    if (typeof navigator !== "undefined") void clearPushDevice();
  }
  if (typeof window !== "undefined")
    localStorage.setItem("active_lodge_id", id);
}
export function getActiveUserId() {
  return typeof window === "undefined"
    ? ""
    : localStorage.getItem("active_user_id") || "";
}
function clearAccountContext() {
  invalidateData();
  if (typeof window === "undefined") return;
  const previous = getActiveUserId();
  if (previous) {
    void clearOfflineUser(previous).catch(() => {});
    void clearPushDevice();
  }
  for (const key of ["active_user_id", "active_lodge_id", "active_lodge_name"])
    localStorage.removeItem(key);
}
let accessSnapshot = "";
function bindAccount(user: any) {
  const signature = JSON.stringify([
    user.id,
    user.is_super_admin,
    user.is_guest,
    user.memberships,
    user.groups,
  ]);
  if (signature !== accessSnapshot) {
    invalidateData();
    accessSnapshot = signature;
  }
  if (typeof window === "undefined") return user;
  const previousUser = getActiveUserId(),
    previousLodge = getActiveLodgeId();
  if (getActiveUserId() !== user.id) clearAccountContext();
  localStorage.setItem("active_user_id", user.id);
  if (user.is_super_admin || user.is_guest) {
    localStorage.removeItem("active_lodge_id");
    localStorage.removeItem("active_lodge_name");
  }
  if (
    !user.is_super_admin &&
    !user.memberships?.some((m: any) => m.lodge_id === getActiveLodgeId())
  ) {
    localStorage.removeItem("active_lodge_id");
    if (user.memberships?.[0]) setActiveLodgeId(user.memberships[0].lodge_id);
  }
  if (
    previousUser === user.id &&
    previousLodge &&
    previousLodge !== getActiveLodgeId()
  )
    window.dispatchEvent(new Event("safarios-lodge-changed"));
  const selected = user.memberships?.find(
    (membership: any) => membership.lodge_id === getActiveLodgeId(),
  );
  if (selected) storeFormatting(selected);
  return user;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public fieldErrors: Record<string, string> = {},
    public code?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}
export function formatApiError(status: number, payload: unknown): ApiError {
  const detail =
    payload && typeof payload === "object" && "detail" in payload
      ? (payload as { detail: unknown }).detail
      : undefined;
  if (
    detail &&
    typeof detail === "object" &&
    !Array.isArray(detail) &&
    "code" in detail
  ) {
    const known: Record<
      string,
      { status: number; message: string; field?: string }
    > = {
      ADMIN_EMAIL_IN_USE: {
        status: 409,
        message: registrationCopy.emailInUse,
        field: "admin_email",
      },
      LODGE_NAME_IN_USE: {
        status: 409,
        message: registrationCopy.nameInUse,
        field: "name",
      },
      PACKAGE_UNAVAILABLE: {
        status: 422,
        message: registrationCopy.packageUnavailable,
        field: "package",
      },
      INVITATION_EMAIL_UNAVAILABLE: {
        status: 503,
        message: registrationCopy.invitationUnavailable,
      },
    };
    const code = typeof detail.code === "string" ? detail.code : "";
    const error = known[code];
    if (error?.status === status)
      return new ApiError(
        error.message,
        status,
        error.field ? { [error.field]: error.message } : {},
        code,
      );
  }
  if (
    status === 503 &&
    detail &&
    typeof detail === "object" &&
    !Array.isArray(detail) &&
    "code" in detail &&
    detail.code === "SIGN_IN_EMAIL_UNAVAILABLE"
  )
    return new ApiError(
      emailSignInCopy.unavailable,
      status,
      {},
      "SIGN_IN_EMAIL_UNAVAILABLE",
    );
  const fields: Record<string, string> = {};
  if (Array.isArray(detail)) {
    for (const issue of detail) {
      if (!issue || typeof issue !== "object") continue;
      const location = Array.isArray(issue.loc)
        ? issue.loc.filter(
            (key: unknown) =>
              typeof key === "string" &&
              !["body", "query", "path"].includes(key as string),
          )
        : [];
      const field = location.at(-1);
      if (!field || fields[field]) continue;
      const type = String(issue.type || "");
      const context =
        issue.ctx && typeof issue.ctx === "object" ? issue.ctx : {};
      const numeric = (key: string, fallback: number) =>
        Number.isFinite(Number(context[key])) ? Number(context[key]) : fallback;
      fields[field] =
        type === "missing"
          ? formCopy.required
          : /email/i.test(String(issue.msg)) || /email/i.test(field)
            ? formCopy.email
            : /too_short/.test(type)
              ? formCopy.short(numeric("min_length", 1))
              : /too_long/.test(type)
                ? formCopy.long(numeric("max_length", 200))
                : field === "timezone"
                  ? formCopy.timezoneChoice
                  : /date|time_parsing/.test(type)
                    ? formCopy.date
                    : /int_/.test(type)
                      ? formCopy.wholeNumber
                      : /float_|decimal_/.test(type)
                        ? formCopy.number
                        : /uuid_/.test(type)
                          ? formCopy.identifier
                          : type === "greater_than_equal"
                            ? formCopy.minimum(numeric("ge", 0))
                            : type === "greater_than"
                              ? formCopy.minimum(numeric("gt", 0), true)
                              : type === "less_than_equal"
                                ? formCopy.maximum(numeric("le", 0))
                                : type === "less_than"
                                  ? formCopy.maximum(numeric("lt", 0), true)
                                  : /enum|literal_error/.test(type)
                                    ? formCopy.choice
                                    : /pattern_mismatch/.test(type)
                                      ? formCopy.pattern
                                      : formCopy.invalid;
    }
    return new ApiError(formCopy.review, status, fields);
  }
  // 5xx details may contain implementation information: never expose them.
  const code = typeof detail === "string" ? detail : undefined;
  const fallback =
    status >= 500
      ? formCopy.unavailable
      : status === 401
        ? formCopy.expired
        : status === 403
          ? formCopy.forbidden
          : status === 409
            ? formCopy.conflict
            : formCopy.failed;
  const safe =
    code &&
    code.length <= 300 &&
    !/[{}\[\]<>]|Traceback|sqlalchemy|psycopg/i.test(code);
  return new ApiError(
    status >= 500 ? fallback : safe ? code : fallback,
    status,
    {},
    code,
  );
}

type RequestOptions = RequestInit & { silent?: boolean };
async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
  const actor = getActiveUserId(),
    lodge = getActiveLodgeId();
  const read =
    !init.method || ["GET", "HEAD"].includes(init.method.toUpperCase());
  const locked = () =>
    typeof localStorage !== "undefined" &&
    !!localStorage.getItem("safarios_local_signout") &&
    !/^\/api\/v1\/auth\/(login|logout|activate|invitations\/preview|password-reset\/(request|confirm))$/.test(
      path,
    );
  const load = async () => {
    if (locked() || actor !== getActiveUserId() || lodge !== getActiveLodgeId())
      throw new ApiError(instantCopy.contextChanged, 409);
    const result = await networkRequest<T>(path, init);
    if (
      path !== "/api/v1/auth/me" &&
      (locked() || actor !== getActiveUserId() || lodge !== getActiveLodgeId())
    )
      throw new ApiError(instantCopy.contextChanged, 409);
    return result;
  };
  if (
    read &&
    (/^\/api\/v1\/lodges\/[^/]+\/(tasks|requests|rooms|housekeeping-jobs|maintenance)$/.test(
      path,
    ) ||
      /^\/api\/v1\/auth\/notifications(\?|\/summary|$)/.test(path))
  )
    return cachedRead(`${actor}:${lodge}:${path}`, load);
  if (!read) invalidateData();
  try {
    return await load();
  } finally {
    if (!read) invalidateData();
  }
}
async function networkRequest<T>(path: string, init: RequestOptions = {}) {
  const { silent, ...fetchInit } = init;
  const form = originatingForm();
  const reportFormError = (message: string) => {
    // Authentication screens already render their own in-form error summary.
    if (!/^\/api\/v1\/(guest\/)?auth\//.test(path))
      form?.dispatchEvent(
        new CustomEvent("safarios-form-error", { detail: message }),
      );
  };
  const headers = new Headers(init.headers || {});
  const expectedUser = getActiveUserId();
  const activeLodge = getActiveLodgeId();
  if (
    activeLodge &&
    path !== "/api/v1/auth/me" &&
    !headers.has("X-Lodge-Context")
  )
    headers.set("X-Lodge-Context", activeLodge);
  if (
    expectedUser &&
    path !== "/api/v1/auth/me" &&
    !headers.has("X-Expected-User-Id")
  )
    headers.set("X-Expected-User-Id", expectedUser);
  if (init.body && !(init.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  if (init.method && !["GET", "HEAD"].includes(init.method.toUpperCase())) {
    const csrf = readCookie("lodge_csrf");
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  const res = await fetch(`${API_URL}${path}`, {
    ...fetchInit,
    headers,
    credentials: "include",
    cache: "no-store",
  }).catch(() => {
    const error = new ApiError(formCopy.connection, 0);
    reportFormError(error.message);
    if (
      !silent &&
      init.method &&
      !["GET", "HEAD"].includes(init.method.toUpperCase()) &&
      !path.startsWith("/api/v1/auth/")
    )
      toast.error(
        "Connection interrupted. Check the record before trying again.",
        { id: `action:${path}` },
      );
    throw error;
  });
  if (
    res.status === 401 &&
    typeof window !== "undefined" &&
    !location.pathname.startsWith("/login") &&
    !location.pathname.startsWith("/activate") &&
    !location.pathname.startsWith("/guest")
  )
    location.href = "/login";
  if (!res.ok) {
    if ([401, 403, 409].includes(res.status)) invalidateData();
    const payload = await res.json().catch(() => null);
    const error = formatApiError(res.status, payload);
    reportFormError(error.message);
    if (
      res.status === 403 &&
      error.code?.includes("not enabled for this lodge subscription") &&
      typeof window !== "undefined"
    ) {
      window.dispatchEvent(new Event("safarios-feature-unavailable"));
    }
    if (form && Object.keys(error.fieldErrors).length)
      form.dispatchEvent(
        new CustomEvent("safarios-field-errors", { detail: error.fieldErrors }),
      );
    if (
      !silent &&
      init.method &&
      !["GET", "HEAD"].includes(init.method.toUpperCase()) &&
      !path.startsWith("/api/v1/auth/")
    )
      toast.error(error.message, { id: `action:${path}` });
    throw error;
  }
  const result = res.status === 204 ? undefined : await res.json();
  if (!silent)
    actionFeedback(path, (init.method || "GET").toUpperCase(), result);
  return result as T;
}
const lodgePath = (suffix: string) => {
  const id = getActiveLodgeId();
  if (!id) throw new Error("No lodge selected");
  return `/api/v1/lodges/${id}/${suffix}`;
};
type AccountScope = { userId: string; lodgeId: string; silent?: boolean };
const scopedPath = (name: string, scope?: AccountScope) =>
  scope ? `/api/v1/lodges/${scope.lodgeId}/${name}` : lodgePath(name);
const scopedHeaders = (scope?: AccountScope) =>
  scope ? { "X-Expected-User-Id": scope.userId } : undefined;
const tenantCollection = (name: string) => ({
  list: <T = any[]>() => request<T>(lodgePath(name)),
  create: <T = any>(body: any, scope?: AccountScope) =>
    request<T>(scopedPath(name, scope), {
      method: "POST",
      headers: scopedHeaders(scope),
      body: JSON.stringify(body),
    }),
  update: <T = any>(recordId: string, body: any, scope?: AccountScope) =>
    request<T>(scopedPath(`${name}/${recordId}`, scope), {
      method: "PATCH",
      silent: scope?.silent,
      headers: scopedHeaders(scope),
      body: JSON.stringify(body),
    }),
});

const LOCAL_SIGNOUT = "safarios_local_signout";
async function finishPendingSignout() {
  if (typeof localStorage === "undefined") return false;
  const previous = localStorage.getItem(LOCAL_SIGNOUT);
  if (!previous) return false;
  await clearOfflineUser(previous);
  try {
    await request("/api/v1/auth/logout", {
      method: "POST",
      silent: true,
      headers: { "X-Expected-User-Id": previous },
    });
  } catch (error) {
    if (!(error instanceof ApiError) || ![401, 403, 409].includes(error.status))
      throw error;
  }
  if (localStorage.getItem(LOCAL_SIGNOUT) === previous)
    localStorage.removeItem(LOCAL_SIGNOUT);
  return true;
}

export const authApi = {
  login: async (
    email: string,
    password: string,
    otp?: string,
    recovery_code?: string,
    emailProof: EmailProof = {},
  ) => {
    await finishPendingSignout();
    return request<any>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email,
        password,
        otp: otp || undefined,
        recovery_code: recovery_code || undefined,
        ...emailProof,
      }),
    });
  },
  previewInvitation: (token: string) =>
    request<any>("/api/v1/auth/invitations/preview", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  activate: async (token: string, password: string) => {
    await finishPendingSignout();
    return request("/api/v1/auth/activate", {
      method: "POST",
      body: JSON.stringify({ token, password }),
    });
  },
  logout: async () => {
    invalidateData();
    const actor = getActiveUserId();
    if (actor) localStorage.setItem(LOCAL_SIGNOUT, actor);
    const cleanup = await Promise.allSettled([
      actor ? clearOfflineUser(actor) : Promise.resolve(),
      clearPushDevice(),
    ]);
    let ended = false;
    try {
      if (typeof navigator === "undefined" || navigator.onLine) {
        await request("/api/v1/auth/logout", { method: "POST", silent: true });
        ended = true;
      }
    } catch {
      /* Offline sign-out locks this device; reconnect finishes revocation. */
    } finally {
      if (getActiveUserId() === actor) clearAccountContext();
      if (
        ended &&
        cleanup.every((result) => result.status === "fulfilled") &&
        localStorage.getItem(LOCAL_SIGNOUT) === actor
      )
        localStorage.removeItem(LOCAL_SIGNOUT);
    }
  },
  me: async () => {
    if (
      typeof localStorage !== "undefined" &&
      localStorage.getItem(LOCAL_SIGNOUT)
    ) {
      await finishPendingSignout().catch(() => {});
      throw new ApiError(formCopy.expired, 401);
    }
    return request<any>("/api/v1/auth/me").then(bindAccount);
  },
  requestPasswordReset: (email: string) =>
    request<any>("/api/v1/auth/password-reset/request", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  confirmPasswordReset: (token: string, password: string) =>
    request<any>("/api/v1/auth/password-reset/confirm", {
      method: "POST",
      body: JSON.stringify({ token, password }),
    }),
  mfaSetup: () => request<any>("/api/v1/auth/mfa/setup", { method: "POST" }),
  mfaConfirm: (code: string) =>
    request<any>("/api/v1/auth/mfa/confirm", {
      method: "POST",
      body: JSON.stringify({ code }),
    }),
  mfaRegenerate: (code: string, current_password: string) =>
    request<any>("/api/v1/auth/mfa/recovery-codes", {
      method: "POST",
      body: JSON.stringify({ code, current_password }),
    }),
  mfaDisable: (code: string, current_password: string) =>
    request<any>("/api/v1/auth/mfa/disable", {
      method: "POST",
      body: JSON.stringify({ code, current_password }),
    }),
};

export const lodgeApi: any = {
  dashboard: () =>
    request<any>(lodgePath("dashboard").replace(/\/dashboard$/, "/dashboard")),
  guests: tenantCollection("guests").list,
  createGuest: tenantCollection("guests").create,
  updateGuest: tenantCollection("guests").update,
  guestCommunications: (id: string, offset = 0, scope?: AccountScope) =>
    request<any>(
      scopedPath(
        `guests/${id}/communications?limit=25&offset=${offset}`,
        scope,
      ),
      { headers: scopedHeaders(scope) },
    ),
  logGuestCommunication: (id: string, body: unknown, scope?: AccountScope) =>
    request<any>(scopedPath(`guests/${id}/communications`, scope), {
      method: "POST",
      headers: scopedHeaders(scope),
      body: JSON.stringify(body),
    }),
  tasks: tenantCollection("tasks").list,
  createTask: tenantCollection("tasks").create,
  updateTask: tenantCollection("tasks").update,
  taskHistory: (id: string, offset = 0, scope?: AccountScope) =>
    request<any>(
      scopedPath(`tasks/${id}/history?limit=25&offset=${offset}`, scope),
      { headers: scopedHeaders(scope) },
    ),
  rooms: tenantCollection("rooms").list,
  createRoom: tenantCollection("rooms").create,
  updateRoom: tenantCollection("rooms").update,
  maintenance: tenantCollection("maintenance").list,
  createMaintenance: tenantCollection("maintenance").create,
  updateMaintenance: tenantCollection("maintenance").update,
};

export const operationsApi = {
  staff: {
    ...tenantCollection("staff"),
    resendInvitation: (id: string) =>
      request<any>(lodgePath(`staff/${id}/invitation/resend`), {
        method: "POST",
      }),
    invite: (id: string, role_key: string) =>
      request<any>(lodgePath(`staff/${id}/invite`), {
        method: "POST",
        body: JSON.stringify({ role_key }),
      }),
    assignCustomRole: (
      id: string,
      custom_role_id: string | null,
      preset_role_key?: string,
    ) =>
      request<any>(lodgePath(`staff/${id}/custom-role`), {
        method: "PATCH",
        body: JSON.stringify({ custom_role_id, preset_role_key }),
      }),
  },
  departments: tenantCollection("departments"),
  stays: tenantCollection("stays"),
  requests: {
    ...tenantCollection("requests"),
    createTask: (id: string) =>
      request(lodgePath(`requests/${id}/create-task`), { method: "POST" }),
  },
  vehicles: tenantCollection("vehicles"),
  checklists: tenantCollection("vehicle-checklists"),
  fuel: tenantCollection("fuel"),
  activities: tenantCollection("activities"),
  transfers: tenantCollection("transfers"),
  wildlife: {
    ...tenantCollection("wildlife"),
    uploadUrl: (body: any, scope?: AccountScope) =>
      request<any>(scopedPath("wildlife/media/upload-url", scope), {
        method: "POST",
        headers: scopedHeaders(scope),
        body: JSON.stringify(body),
      }),
    registerMedia: (body: any, scope?: AccountScope) =>
      request<any>(scopedPath("wildlife/media", scope), {
        method: "POST",
        headers: scopedHeaders(scope),
        body: JSON.stringify(body),
      }),
    downloadUrl: (id: string) =>
      request<any>(lodgePath(`wildlife/media/${id}/download-url`)),
  },
  rangerToday: () => request<any>(lodgePath("ranger/today")),
  hr: {
    leaves: {
      list: () => request<any[]>(lodgePath("hr/leaves")),
      create: (body: any) =>
        request<any>(lodgePath("hr/leaves"), {
          method: "POST",
          body: JSON.stringify(body),
        }),
      update: (id: string, body: any) =>
        request<any>(lodgePath(`hr/leaves/${id}`), {
          method: "PATCH",
          body: JSON.stringify(body),
        }),
    },
    credentials: {
      list: () => request<any[]>(lodgePath("hr/credentials")),
      create: (body: any) =>
        request<any>(lodgePath("hr/credentials"), {
          method: "POST",
          body: JSON.stringify(body),
        }),
    },
    training: {
      list: () => request<any[]>(lodgePath("hr/training")),
      create: (body: any) =>
        request<any>(lodgePath("hr/training"), {
          method: "POST",
          body: JSON.stringify(body),
        }),
    },
    shifts: {
      list: () => request<any[]>(lodgePath("hr/shifts")),
      create: (body: any) =>
        request<any>(lodgePath("hr/shifts"), {
          method: "POST",
          body: JSON.stringify(body),
        }),
      update: (id: string, body: any) =>
        request<any>(lodgePath(`hr/shifts/${id}`), {
          method: "PATCH",
          body: JSON.stringify(body),
        }),
    },
    incidents: {
      list: () => request<any[]>(lodgePath("hr/incidents")),
      create: (body: any) =>
        request<any>(lodgePath("hr/incidents"), {
          method: "POST",
          body: JSON.stringify(body),
        }),
    },
    performance: {
      list: () => request<any[]>(lodgePath("hr/performance")),
      create: (body: any) =>
        request<any>(lodgePath("hr/performance"), {
          method: "POST",
          body: JSON.stringify(body),
        }),
    },
  },
  roles: {
    catalog: () => request<any>(lodgePath("role-catalog")),
    list: () => request<any[]>(lodgePath("custom-roles")),
    permissions: () => request<any[]>(lodgePath("available-permissions")),
    create: (body: any) =>
      request<any>(lodgePath("custom-roles"), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (id: string, body: any) =>
      request<any>(lodgePath(`custom-roles/${id}`), {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
  },
  housekeeping: {
    list: () => request<any[]>(lodgePath("housekeeping-jobs")),
    create: (body: any) =>
      request<any>(lodgePath("housekeeping-jobs"), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (id: string, body: any, scope?: AccountScope) =>
      request<any>(scopedPath(`housekeeping-jobs/${id}`, scope), {
        silent: scope?.silent,
        headers: scopedHeaders(scope),
        method: "PATCH",
        body: JSON.stringify(body),
      }),
  },
  taskWorkflow: {
    checklist: (id: string) =>
      request<any[]>(lodgePath(`tasks/${id}/checklist`)),
    addChecklist: (id: string, body: any) =>
      request<any>(lodgePath(`tasks/${id}/checklist`), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    updateChecklist: (id: string, item: string, completed: boolean) =>
      request<any>(lodgePath(`tasks/${id}/checklist/${item}`), {
        method: "PATCH",
        body: JSON.stringify({ completed }),
      }),
    comments: (id: string) => request<any[]>(lodgePath(`tasks/${id}/comments`)),
    addComment: (id: string, body: string) =>
      request<any>(lodgePath(`tasks/${id}/comments`), {
        method: "POST",
        body: JSON.stringify({ body }),
      }),
  },
  maintenanceAssets: {
    list: () => request<any[]>(lodgePath("maintenance-assets")),
    create: (body: any) =>
      request<any>(lodgePath("maintenance-assets"), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    parts: (ticket: string) =>
      request<any[]>(lodgePath(`maintenance/${ticket}/parts`)),
    addPart: (ticket: string, body: any) =>
      request<any>(lodgePath(`maintenance/${ticket}/parts`), {
        method: "POST",
        body: JSON.stringify(body),
      }),
  },
  feedback: {
    list: () => request<any[]>(lodgePath("feedback")),
    create: (body: any) =>
      request<any>(lodgePath("feedback"), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (id: string, body: any) =>
      request<any>(lodgePath(`feedback/${id}`), {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
  },
  foodBeverage: {
    list: () => request<any[]>(lodgePath("food-beverage/meals")),
    create: (body: any) =>
      request<any>(lodgePath("food-beverage/meals"), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (id: string, body: any) =>
      request<any>(lodgePath(`food-beverage/meals/${id}`), {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
  },
  taskAttachments: {
    list: (taskId: string) =>
      request<any[]>(lodgePath(`tasks/${taskId}/attachments`)),
    uploadUrl: (taskId: string, body: any) =>
      request<any>(lodgePath(`tasks/${taskId}/attachments/upload-url`), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    register: (taskId: string, body: any) =>
      request<any>(lodgePath(`tasks/${taskId}/attachments`), {
        method: "POST",
        body: JSON.stringify(body),
      }),
    download: (taskId: string, id: string) =>
      request<any>(lodgePath(`tasks/${taskId}/attachments/${id}/download-url`)),
  },
};

export const intelligenceApi = {
  notifications: () => request<any[]>(lodgePath("notifications")),
  markNotificationRead: (id: string) =>
    request(lodgePath(`notifications/${id}/read`), { method: "POST" }),
  notificationPreferences: () =>
    request<any>(lodgePath("notification-preferences")),
  updateNotificationPreferences: (body: any) =>
    request<any>(lodgePath("notification-preferences"), {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  notificationDeliveries: () =>
    request<any[]>(lodgePath("notification-deliveries")),
  operationalMemory: (params: Record<string, string | undefined> = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v) q.set(k, v);
    });
    return request<any[]>(
      lodgePath(`operational-memory${q.toString() ? `?${q}` : ""}`),
    );
  },
  reportSummary: (start?: string, end?: string) => {
    const q = new URLSearchParams();
    if (start) q.set("start", start);
    if (end) q.set("end", end);
    return request<any>(
      lodgePath(`reports/summary${q.toString() ? `?${q}` : ""}`),
    );
  },
};

export const lodgeBrandingApi = {
  get: (id: string) =>
    request<{
      display_name: string;
      logo_url: string | null;
      platform_name: string;
    }>(`/api/v1/lodges/${id}/branding`),
};

export const superApi = {
  inviteUser: (body: { email: string; full_name: string }) =>
    request<any>("/api/v1/platform/users/invite", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  resendInvitation: (id: string) =>
    request<any>(`/api/v1/platform/users/${id}/invitation`, { method: "POST" }),
  emailStatus: () => request<any>("/api/v1/platform/email"),
  testEmail: () =>
    request<any>("/api/v1/platform/email/test", { method: "POST" }),
  retryEmail: (id: string) =>
    request<any>(`/api/v1/platform/email/${id}/retry`, { method: "POST" }),
  updateBranding: (
    id: string,
    body: { display_name: string; logo_base64?: string; remove_logo?: boolean },
  ) =>
    request(`/api/v1/platform/lodges/${id}/branding`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  lodges: () => request<any[]>("/api/v1/platform/lodges"),
  createLodge: (body: any) =>
    request<any>("/api/v1/platform/lodges", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateSubscription: (id: string, body: any) =>
    request(`/api/v1/platform/lodges/${id}/subscription`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  platformNotifications: () => request<any[]>("/api/v1/platform/notifications"),
  plans: () => request<any[]>("/api/v1/platform/plans"),
  updatePlan: (key: string, body: any) =>
    request<any>(`/api/v1/platform/plans/${encodeURIComponent(key)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  lodgeEntitlements: (id: string) =>
    request<any>(`/api/v1/platform/lodges/${id}/entitlements`),
  setEntitlement: (
    id: string,
    feature_key: string,
    enabled: boolean | null,
    reason: string,
  ) =>
    request<any>(`/api/v1/platform/lodges/${id}/entitlements`, {
      method: "PATCH",
      body: JSON.stringify({ feature_key, enabled, reason }),
    }),
  audit: () => request<any[]>("/api/v1/platform/audit"),
  users: () => request<any[]>("/api/v1/platform/users"),
};

export { request };

export const accountNotificationsApi = {
  list: (unread = false, severity = "") =>
    request<any[]>(
      `/api/v1/auth/notifications?unread_only=${unread}${severity ? "&severity=" + encodeURIComponent(severity) : ""}`,
    ),
  summary: () =>
    request<{ unread: number }>("/api/v1/auth/notifications/summary"),
  read: (id: string, silent = false) =>
    request(`/api/v1/auth/notifications/${id}/read`, {
      method: "POST",
      silent,
    }),
  readAll: (silent = false) =>
    request("/api/v1/auth/notifications/read-all", { method: "POST", silent }),
  archive: (id: string) =>
    request(`/api/v1/auth/notifications/${id}/archive`, { method: "POST" }),
  preferences: () => request<any>("/api/v1/auth/notification-preferences"),
  updatePreferences: (body: {
    email_enabled: boolean;
    email_min_severity: string;
  }) =>
    request<any>("/api/v1/auth/notification-preferences", {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
};

export const groupsApi = {
  resendAdmin: (lodge: string, id: string) =>
    request<any>(
      `/api/v1/lodges/${lodge}/administrators/${id}/invitation/resend`,
      { method: "POST" },
    ),
  revokeAdmin: (lodge: string, id: string) =>
    request<any>(`/api/v1/lodges/${lodge}/administrators/${id}/revoke-access`, {
      method: "POST",
    }),
  restoreAdmin: (lodge: string, id: string) =>
    request<any>(
      `/api/v1/lodges/${lodge}/administrators/${id}/restore-access`,
      { method: "POST" },
    ),
  list: () => request<any[]>("/api/v1/platform/groups"),
  create: (body: any) =>
    request<any>("/api/v1/platform/groups", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  update: (id: string, body: any) =>
    request<any>(`/api/v1/platform/groups/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  overview: (id: string) => request<any>(`/api/v1/groups/${id}/overview`),
  inviteAdmin: (id: string, body: any) =>
    request<any>(`/api/v1/lodges/${id}/administrators/invite`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

export const lodgePreferencesApi = {
  get: async () => {
    const result = await request<any>(lodgePath("preferences"));
    storeFormatting(result);
    return result;
  },
  update: async (body: { date_format: string; currency: string }) => {
    const result = await request<any>(lodgePath("preferences"), {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    storeFormatting(result);
    return result;
  },
};

export const featureAccessApi = {
  info: (feature: string) =>
    request<any>(
      lodgePath(`feature-access?feature_key=${encodeURIComponent(feature)}`),
    ),
  review: (feature_key: string, reason: string) =>
    request<any>(lodgePath("access-reviews"), {
      method: "POST",
      body: JSON.stringify({ feature_key, reason }),
    }),
};

export const aiApi = {
  action: (
    conversationId: string,
    actionId: string,
    kind: "review" | "confirm" | "cancel",
    token?: string,
  ) =>
    request<any>(
      lodgePath(
        `ai/conversations/${encodeURIComponent(conversationId)}/actions/${encodeURIComponent(actionId)}/${kind}`,
      ),
      { method: "POST", ...(token ? { body: JSON.stringify({ token }) } : {}) },
    ),
  status: (scope: "lodge" | "group" = "lodge") =>
    request<any>(
      lodgePath(scope === "group" ? "ai/status?scope=group" : "ai/status"),
    ),
  conversations: (scope: "lodge" | "group" = "lodge") =>
    request<any[]>(
      lodgePath(
        scope === "group" ? "ai/conversations?scope=group" : "ai/conversations",
      ),
    ),
  create: (scope: "lodge" | "group" = "lodge") =>
    request<any>(lodgePath("ai/conversations"), {
      method: "POST",
      ...(scope === "group" ? { body: JSON.stringify({ scope }) } : {}),
    }),
  messages: (id: string) =>
    request<any[]>(
      lodgePath(`ai/conversations/${encodeURIComponent(id)}/messages`),
    ),
  send: (id: string, content: string) =>
    request<any>(
      lodgePath(`ai/conversations/${encodeURIComponent(id)}/messages`),
      {
        method: "POST",
        body: JSON.stringify({ request_id: crypto.randomUUID(), content }),
      },
    ),
};

export const knowledgeApi = {
  list: () => request<any>(lodgePath("ai/knowledge")),
  upload: (body: FormData) =>
    request<any>(lodgePath("ai/knowledge"), { method: "POST", body }),
  process: (id: string) =>
    request<any>(lodgePath(`ai/knowledge/${encodeURIComponent(id)}/process`), {
      method: "POST",
    }),
  remove: (id: string) =>
    request<any>(lodgePath(`ai/knowledge/${encodeURIComponent(id)}`), {
      method: "DELETE",
    }),
  share: (
    id: string,
    body: { visibility: string; department_id: string | null },
  ) =>
    request<any>(lodgePath(`ai/knowledge/${encodeURIComponent(id)}`), {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  download: (id: string) =>
    request<any>(lodgePath(`ai/knowledge/${encodeURIComponent(id)}/download`)),
};

export const aiReportApi = {
  list: (scope: "lodge" | "group" = "lodge") =>
    request<any>(lodgePath(`ai/reports?scope=${scope}`)),
  save: (payload: any) =>
    request<any>(lodgePath("ai/reports/schedules"), {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  run: (id: string) =>
    request<any>(
      lodgePath(`ai/reports/schedules/${encodeURIComponent(id)}/run`),
      { method: "POST" },
    ),
  read: (id: string) =>
    request<any>(lodgePath(`ai/reports/${encodeURIComponent(id)}`)),
};

export const offlineApi = {
  apply: (body: unknown, scope: AccountScope) =>
    request(scopedPath("offline-actions", scope), {
      method: "POST",
      silent: true,
      headers: { ...scopedHeaders(scope), "X-Lodge-Context": scope.lodgeId },
      body: JSON.stringify(body),
    }),
  sighting: (body: unknown, scope: AccountScope) =>
    request<any>(scopedPath("offline-sightings", scope), {
      method: "POST",
      silent: true,
      headers: { ...scopedHeaders(scope), "X-Lodge-Context": scope.lodgeId },
      body: JSON.stringify(body),
    }),
};
export const browserPushApi = {
  preferences: () => request<any>(lodgePath("push/preferences")),
  save: (body: unknown) =>
    request<any>(lodgePath("push/preferences"), {
      method: "PATCH",
      silent: true,
      body: JSON.stringify(body),
    }),
  subscribe: (body: unknown) =>
    request<any>(lodgePath("push/subscriptions"), {
      method: "POST",
      silent: true,
      body: JSON.stringify(body),
    }),
  unsubscribe: (id: string, lodge_id: string) =>
    request("/api/v1/auth/push/subscriptions", {
      method: "DELETE",
      silent: true,
      body: JSON.stringify({ id, lodge_id }),
    }),
};

// Guest scope is explicit and is never inferred from the staff lodge selector.
export type GuestScope = { userId: string; accessId: string };
const guestPath = (scope: GuestScope, suffix = "") =>
  `/api/v1/guest/access/${scope.accessId}${suffix}`;
const guestOptions = (scope: GuestScope) => ({
  silent: true,
  headers: { "X-Expected-User-Id": scope.userId },
});
export const guestApi = {
  login: async (
    email: string,
    password: string,
    otp?: string,
    recovery_code?: string,
    emailProof: EmailProof = {},
  ) => {
    await finishPendingSignout();
    return request<any>("/api/v1/guest/auth/login", {
      method: "POST",
      silent: true,
      body: JSON.stringify({
        email,
        password,
        otp: otp || undefined,
        recovery_code: recovery_code || undefined,
        ...emailProof,
      }),
    });
  },
  accesses: () => request<any>("/api/v1/guest/accesses", { silent: true }),
  snapshot: (scope: GuestScope) =>
    request<any>(guestPath(scope), guestOptions(scope)),
  itinerary: (scope: GuestScope) =>
    request<any[]>(guestPath(scope, "/itinerary"), guestOptions(scope)),
  requests: (scope: GuestScope) =>
    request<any[]>(guestPath(scope, "/requests"), guestOptions(scope)),
  submit: (scope: GuestScope, body: any) =>
    request<any>(guestPath(scope, "/requests"), {
      ...guestOptions(scope),
      method: "POST",
      body: JSON.stringify(body),
    }),
  notices: (scope: GuestScope) =>
    request<any[]>(guestPath(scope, "/notifications"), guestOptions(scope)),
  readNotice: (scope: GuestScope, id: string) =>
    request(guestPath(scope, `/notifications/${id}/read`), {
      ...guestOptions(scope),
      method: "POST",
    }),
  messages: (scope: GuestScope) =>
    request<any[]>(guestPath(scope, "/ai/messages"), guestOptions(scope)),
  ask: (scope: GuestScope, body: any) =>
    request<any>(guestPath(scope, "/ai/messages"), {
      ...guestOptions(scope),
      method: "POST",
      body: JSON.stringify(body),
    }),
  clearChat: (scope: GuestScope) =>
    request(guestPath(scope, "/ai/messages"), {
      ...guestOptions(scope),
      method: "DELETE",
    }),
};
export const guestPortalAdminApi = {
  access: (guestId: string, scope: AccountScope) =>
    request<any>(scopedPath(`guest-portal/guests/${guestId}`, scope), {
      headers: scopedHeaders(scope),
    }),
  invite: (guestId: string, stayId: string, scope: AccountScope) =>
    request<any>(scopedPath(`guest-portal/guests/${guestId}/invite`, scope), {
      method: "POST",
      headers: scopedHeaders(scope),
      body: JSON.stringify({ stay_id: stayId }),
      silent: true,
    }),
  revoke: (id: string, scope: AccountScope) =>
    request(scopedPath(`guest-portal/access/${id}/revoke`, scope), {
      method: "POST",
      headers: scopedHeaders(scope),
      silent: true,
    }),
  content: (scope: AccountScope) =>
    request<any[]>(scopedPath("guest-portal/content", scope), {
      headers: scopedHeaders(scope),
    }),
  save: (body: any, id: string | null, scope: AccountScope) =>
    request<any>(
      scopedPath("guest-portal/content" + (id ? `/${id}` : ""), scope),
      {
        method: id ? "PUT" : "POST",
        headers: scopedHeaders(scope),
        body: JSON.stringify(body),
        silent: true,
      },
    ),
};
