/**
 * Connect a remote MCP server to the organization's agents, in four steps (FR-PLG-04; P10
 * slices 26-27): Choose a connector, Connect (its URL and how it signs in), Discover (what it
 * offers, each tool checked and scanned, and the roles that get it) and Done (switch it on).
 *
 * Nothing is stored before "Add to organization": Discover asks the server through the API
 * (POST …/plugins/discover with a pasted key, or the sign-in's own look at it after OAuth). A
 * sign-in opens the service in a popup; the popup comes back to /settings/plugins/oauth, which
 * tells this window, and the sign-in is followed until the worker has connected it.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  ChevronLeft,
  CircleAlert,
  KeyRound,
  LogIn,
  Search,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useId, useState } from "react";

import { api, call, type Schemas } from "@/api/http";
import { ProblemAlert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { useDialog } from "@/components/ui/use-dialog";
import { roleInfo } from "@/features/execution/roles";
import { scanOf } from "@/features/playbooks/playbooks";
import {
  ANY_SERVER,
  type AuthKind,
  CATEGORIES,
  type Connector,
  type ConnectorCategory,
  CONNECTORS,
  findConnectors,
  initialsOf,
  logoFill,
  pluginIdOf,
} from "@/features/plugins/catalog";
import {
  defaultRoles,
  defaultTools,
  type Discovery,
  fieldErrorType,
  manifestOf,
  SIGN_IN_MESSAGE,
  toolBadge,
} from "@/features/plugins/connect";
import { cn } from "@/lib/utils";

type Plugin = Schemas["PluginOut"];
type SignIn = Schemas["PluginSignInOut"];
type Step = "choose" | "connect" | "discover" | "done";

const STEPS: { id: Step; label: string }[] = [
  { id: "choose", label: "Choose" },
  { id: "connect", label: "Connect" },
  { id: "discover", label: "Discover" },
  { id: "done", label: "Done" },
];

const AUTH_LABEL: Record<AuthKind, string> = { oauth: "OAuth", api_key: "API key", none: "None" };

export function ConnectWizard({
  orgId,
  onClose,
  onInstalled,
}: {
  orgId: string;
  onClose: () => void;
  onInstalled: (plugin: Plugin) => Promise<void>;
}) {
  const titleId = useId();
  const dialog = useDialog(onClose);
  const [step, setStep] = useState<Step>("choose");
  const [connector, setConnector] = useState<Connector | null>(null);
  const [discovery, setDiscovery] = useState<Discovery | null>(null);
  const [form, setForm] = useState<ConnectForm>(blankForm(ANY_SERVER));
  const [installed, setInstalled] = useState<Plugin | null>(null);

  const choose = (picked: Connector) => {
    setConnector(picked);
    setForm(blankForm(picked));
    setDiscovery(null);
    setStep("connect");
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 max-sm:p-0">
      <button
        type="button"
        aria-label="Close"
        tabIndex={-1}
        className="absolute inset-0 cursor-default bg-black/40"
        onClick={onClose}
      />
      <div
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="relative flex max-h-[min(52rem,92vh)] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-border bg-card text-card-foreground shadow-2xl outline-none max-sm:h-full max-sm:max-h-none max-sm:rounded-none"
      >
        <header className="flex flex-wrap items-center gap-x-6 gap-y-3 border-b border-border px-6 py-4">
          <h2 id={titleId} className="flex min-w-0 items-center gap-3 text-lg font-semibold">
            {connector ? (
              <ConnectorMark connector={connector} className="size-9" />
            ) : (
              <span className="flex size-9 items-center justify-center rounded-lg border border-border">
                <Sparkles aria-hidden="true" className="size-4" />
              </span>
            )}
            <span className="truncate">
              {connector
                ? `${connector.name}${connector === ANY_SERVER ? "" : " (MCP)"}`
                : "Connect"}
            </span>
          </h2>
          <Stepper current={step} />
          <button
            type="button"
            aria-label="Close the wizard"
            className="ml-auto rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
            onClick={onClose}
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        </header>

        {step === "choose" ? (
          <ChooseStep onChoose={choose} />
        ) : step === "connect" && connector ? (
          <ConnectStep
            orgId={orgId}
            connector={connector}
            form={form}
            setForm={setForm}
            onBack={() => {
              setStep("choose");
            }}
            onDiscovered={(found) => {
              setDiscovery(found);
              setStep("discover");
            }}
          />
        ) : step === "discover" && connector && discovery ? (
          <DiscoverStep
            orgId={orgId}
            connector={connector}
            form={form}
            discovery={discovery}
            onBack={() => {
              setStep("connect");
            }}
            onInstalled={async (plugin) => {
              setInstalled(plugin);
              setStep("done");
              await onInstalled(plugin);
            }}
          />
        ) : installed ? (
          <DoneStep orgId={orgId} plugin={installed} onClose={onClose} />
        ) : null}
      </div>
    </div>
  );
}

/* --- frame -------------------------------------------------------------------------------- */

function Stepper({ current }: { current: Step }) {
  const index = STEPS.findIndex((s) => s.id === current);
  return (
    <ol
      aria-label="Steps"
      className="flex items-center gap-2 text-sm max-md:order-last max-md:w-full"
    >
      {STEPS.map((s, i) => (
        <li
          key={s.id}
          className="flex items-center gap-2"
          aria-current={i === index ? "step" : undefined}
        >
          {i > 0 ? <span aria-hidden="true" className="h-px w-6 bg-border max-sm:w-3" /> : null}
          <span
            className={cn(
              "flex size-6 shrink-0 items-center justify-center rounded-full border text-xs font-medium",
              i < index &&
                "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
              i === index && "border-foreground bg-foreground text-background",
              i > index && "border-border text-muted-foreground",
            )}
          >
            {i < index ? <Check aria-hidden="true" className="size-3.5" /> : i + 1}
          </span>
          <span
            className={cn(i === index ? "font-medium" : "text-muted-foreground", "max-sm:sr-only")}
          >
            {s.label}
          </span>
        </li>
      ))}
    </ol>
  );
}

function Footer({ children, onBack }: { children: ReactNode; onBack?: () => void }) {
  return (
    <footer className="flex items-center justify-between gap-3 border-t border-border bg-muted/30 px-6 py-4">
      {onBack ? (
        <Button variant="ghost" onClick={onBack}>
          <ChevronLeft aria-hidden="true" className="size-4" />
          Back
        </Button>
      ) : (
        <span />
      )}
      <div className="flex items-center gap-2">{children}</div>
    </footer>
  );
}

const primary = "bg-foreground text-background hover:bg-foreground/90";

function ConnectorMark({ connector, className }: { connector: Connector; className?: string }) {
  const logo = connector.logo;
  if (logo) {
    const any = connector === ANY_SERVER;
    return (
      <span
        aria-hidden="true"
        className={cn(
          "flex size-10 shrink-0 items-center justify-center rounded-lg border",
          any ? "border-violet-200 dark:border-violet-800" : "border-border bg-card",
          className,
        )}
        style={
          any
            ? { backgroundColor: `color-mix(in srgb, ${connector.color} 12%, var(--card))` }
            : undefined
        }
      >
        <svg
          viewBox="0 0 24 24"
          className="size-[55%]"
          fill={any ? connector.color : logoFill(logo.hex)}
        >
          <path d={logo.path} />
        </svg>
      </span>
    );
  }
  return (
    <span
      aria-hidden="true"
      className={cn(
        "flex size-10 shrink-0 items-center justify-center rounded-lg text-xs font-semibold",
        className,
      )}
      style={{
        backgroundColor: `color-mix(in srgb, ${connector.color} 14%, var(--card))`,
        color: `color-mix(in srgb, ${connector.color} 40%, var(--foreground))`,
        boxShadow: `inset 0 0 0 1px color-mix(in srgb, ${connector.color} 22%, transparent)`,
      }}
    >
      {connector === ANY_SERVER ? <Sparkles className="size-4" /> : initialsOf(connector.name)}
    </span>
  );
}

/* --- 1. Choose ----------------------------------------------------------------------------- */

function ChooseStep({ onChoose }: { onChoose: (connector: Connector) => void }) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<ConnectorCategory | "all">("all");
  const shown = findConnectors(query, category);
  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-5">
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
        />
        <Input
          type="search"
          autoFocus
          aria-label="Search connectors"
          placeholder={`Search ${String(CONNECTORS.length + 1)} connectors`}
          className="h-11 pl-9 focus-visible:ring-accent"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
          }}
        />
      </div>
      <div role="radiogroup" aria-label="Category" className="flex flex-wrap gap-2">
        {CATEGORIES.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={category === id}
            className={cn(
              "rounded-md border px-3 py-1.5 text-sm transition-colors",
              category === id
                ? "border-foreground/70 bg-muted font-medium"
                : "border-border text-muted-foreground hover:text-foreground",
            )}
            onClick={() => {
              setCategory(id);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {shown.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">
          No connector matches. Any MCP server can be added by its URL.{" "}
          <button
            type="button"
            className="font-medium text-accent hover:underline"
            onClick={() => {
              onChoose(ANY_SERVER);
            }}
          >
            Add one by URL
          </button>
        </p>
      ) : (
        <ul
          className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3"
          aria-label="Connectors"
        >
          {shown.map((connector) => (
            <li key={connector.id} className={cn(connector === ANY_SERVER && "sm:col-span-2")}>
              <button
                type="button"
                aria-label={connector.name}
                className={cn(
                  "group flex h-full w-full items-center gap-3 rounded-lg border p-3 text-left transition-colors hover:border-foreground/40",
                  connector === ANY_SERVER ? "" : "border-border hover:bg-muted/40",
                )}
                // Tinted from the card's own colour, so it reads in the light and dark themes.
                style={
                  connector === ANY_SERVER
                    ? {
                        backgroundColor: `color-mix(in srgb, ${connector.color} 7%, var(--card))`,
                        borderColor: `color-mix(in srgb, ${connector.color} 35%, transparent)`,
                      }
                    : undefined
                }
                onClick={() => {
                  onChoose(connector);
                }}
              >
                <ConnectorMark connector={connector} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{connector.name}</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {connector === ANY_SERVER ? "MCP server" : connector.summary}
                  </span>
                </span>
                {connector === ANY_SERVER ? (
                  <span className="flex shrink-0 items-center gap-1 rounded-md bg-violet-100 px-2 py-1 text-xs font-medium text-violet-700 dark:bg-violet-900/60 dark:text-violet-200">
                    <Sparkles aria-hidden="true" className="size-3" />
                    Any URL
                  </span>
                ) : null}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* --- 2. Connect ---------------------------------------------------------------------------- */

interface ConnectForm {
  name: string;
  url: string;
  auth: AuthKind;
  token: string;
  clientId: string;
  clientSecret: string;
  ownApp: boolean;
  grantId: string | null;
}

function blankForm(connector: Connector): ConnectForm {
  return {
    name: connector === ANY_SERVER ? "" : connector.name,
    url: connector.url,
    auth: connector.auth[0] ?? "none",
    token: "",
    clientId: "",
    clientSecret: "",
    ownApp: false,
    grantId: null,
  };
}

function ConnectStep({
  orgId,
  connector,
  form,
  setForm,
  onBack,
  onDiscovered,
}: {
  orgId: string;
  connector: Connector;
  form: ConnectForm;
  setForm: (next: ConnectForm) => void;
  onBack: () => void;
  onDiscovered: (discovery: Discovery) => void;
}) {
  const set = (patch: Partial<ConnectForm>) => {
    setForm({ ...form, ...patch });
  };
  const pluginId = pluginIdOf(form.name);
  const urlOk = /^https?:\/\/\S+$/.test(form.url.trim());
  const ways = connector.auth;

  const discover = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/plugins/discover", {
          params: { path: { org_id: orgId } },
          body: {
            url: form.url.trim(),
            timeout_s: 15,
            ...(form.auth === "api_key" && form.token ? { token: form.token } : {}),
          },
        }),
      ),
    onSuccess: onDiscovered,
  });
  const needsSignIn = fieldErrorType(discover.error, "url") === "auth_required";

  const signIn = useSignIn(orgId, form, set);
  const ready =
    Boolean(pluginId) &&
    urlOk &&
    (form.auth === "oauth"
      ? signIn.status?.status === "connected"
      : form.auth === "api_key"
        ? form.token.length > 0
        : true);

  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
        <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_17rem]">
          <form
            aria-label="Connect"
            noValidate
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (ready && form.auth !== "oauth") discover.mutate();
            }}
          >
            <Field
              label="Name"
              error={form.name && !pluginId ? "Use letters in the name" : undefined}
              hint={
                pluginId ? (
                  <>
                    Agents call its tools{" "}
                    <code className="font-mono text-xs">plugin.{pluginId}.…</code>
                  </>
                ) : undefined
              }
            >
              {(props) => (
                <Input
                  {...props}
                  value={form.name}
                  placeholder="Tickets"
                  onChange={(e) => {
                    set({ name: e.target.value });
                  }}
                />
              )}
            </Field>
            <Field
              label="Server URL"
              error={form.url && !urlOk ? "An https:// address" : undefined}
            >
              {(props) => (
                <Input
                  {...props}
                  className="font-mono text-[13px]"
                  value={form.url}
                  placeholder="https://mcp.example.com/mcp"
                  spellCheck={false}
                  onChange={(e) => {
                    set({ url: e.target.value, grantId: null });
                  }}
                />
              )}
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Segmented label="Transport">
                <SegmentOption selected>Streamable HTTP</SegmentOption>
                <SegmentOption
                  disabled
                  title="Servers that speak only SSE are not supported; most also offer Streamable HTTP"
                >
                  SSE
                </SegmentOption>
              </Segmented>
              <Segmented label="Authentication">
                {(["oauth", "api_key", "none"] as const)
                  .filter((kind) => ways.includes(kind))
                  .map((kind) => (
                    <SegmentOption
                      key={kind}
                      selected={form.auth === kind}
                      onSelect={() => {
                        set({ auth: kind });
                        discover.reset();
                      }}
                    >
                      {AUTH_LABEL[kind]}
                    </SegmentOption>
                  ))}
              </Segmented>
            </div>

            {form.auth === "api_key" ? (
              <Field
                label="API key"
                hint={`${connector.keyHint ?? "Sent as a bearer token"}. Sealed; never shown again.`}
              >
                {(props) => (
                  <Input
                    {...props}
                    type="password"
                    autoComplete="off"
                    value={form.token}
                    onChange={(e) => {
                      set({ token: e.target.value });
                    }}
                  />
                )}
              </Field>
            ) : form.auth === "none" ? (
              <p className="text-sm text-muted-foreground">
                Requests are sent without a credential. Use this only for public servers.
              </p>
            ) : (
              <SignInPanel
                connector={connector}
                form={form}
                set={set}
                signIn={signIn}
                ready={Boolean(pluginId) && urlOk}
              />
            )}

            {needsSignIn ? (
              <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                <div className="space-y-2">
                  <p>
                    {form.auth === "api_key"
                      ? "The server did not accept this key."
                      : "This server asks for sign-in."}
                  </p>
                  {ways.includes("oauth") && form.auth !== "oauth" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        set({ auth: "oauth" });
                        discover.reset();
                      }}
                    >
                      Sign in with OAuth instead
                    </Button>
                  ) : null}
                </div>
              </div>
            ) : discover.error ? (
              <ProblemAlert error={discover.error} />
            ) : null}
          </form>

          <aside
            aria-label="Settings"
            className="h-fit space-y-3 rounded-lg border border-border bg-muted/30 p-4 text-sm"
          >
            <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
              Settings
            </h3>
            <p className="flex items-center gap-2">
              <ShieldCheck aria-hidden="true" className="size-4 text-emerald-600" />
              Every tool scanned before use
            </p>
            <p className="flex items-center gap-2">
              <KeyRound aria-hidden="true" className="size-4 text-emerald-600" />
              Credentials sealed
            </p>
            <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-2 border-t border-border pt-3">
              <dt className="text-muted-foreground">Transport</dt>
              <dd className="text-right">Streamable HTTP</dd>
              <dt className="text-muted-foreground">Reaches</dt>
              <dd className="text-right">Public addresses</dd>
              <dt className="text-muted-foreground">Agents</dt>
              <dd className="text-right">None until on</dd>
              <dt className="text-muted-foreground">Managed by</dt>
              <dd className="text-right">Owners, admins</dd>
            </dl>
          </aside>
        </div>
      </div>
      <Footer onBack={onBack}>
        {form.auth === "oauth" ? (
          <Button
            className={primary}
            disabled={!ready || !signIn.status?.discovery}
            onClick={() => {
              if (signIn.status?.discovery) onDiscovered(signIn.status.discovery);
            }}
          >
            Continue
            <ArrowRight aria-hidden="true" className="size-4" />
          </Button>
        ) : (
          <Button
            className={primary}
            disabled={!ready || discover.isPending}
            onClick={() => {
              discover.mutate();
            }}
          >
            {discover.isPending ? "Testing…" : "Test & continue"}
          </Button>
        )}
      </Footer>
    </>
  );
}

function Segmented({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <span className="text-sm font-medium">{label}</span>
      <div role="radiogroup" aria-label={label} className="flex rounded-md bg-muted p-1">
        {children}
      </div>
    </div>
  );
}

function SegmentOption({
  selected = false,
  disabled = false,
  title,
  onSelect,
  children,
}: {
  selected?: boolean;
  disabled?: boolean;
  title?: string;
  onSelect?: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      disabled={disabled}
      title={title}
      className={cn(
        "flex-1 rounded px-3 py-1.5 text-sm whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        selected ? "bg-card font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
      )}
      onClick={onSelect}
    >
      {children}
    </button>
  );
}

/* --- signing in (OAuth) ------------------------------------------------------------------------ */

interface SignInState {
  start: () => void;
  starting: boolean;
  error: unknown;
  status: SignIn | null;
  redirect: string | null;
}

function useSignIn(
  orgId: string,
  form: ConnectForm,
  set: (patch: Partial<ConnectForm>) => void,
): SignInState {
  const client = useQueryClient();
  const [redirect, setRedirect] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: async () => {
      // Opened at the click, before the API answers, so the browser does not block it.
      const popup = window.open("about:blank", "aifp-plugin-sign-in", "popup,width=520,height=720");
      try {
        const started = await call(
          api.POST("/api/v1/orgs/{org_id}/plugins/oauth", {
            params: { path: { org_id: orgId } },
            body: {
              url: form.url.trim(),
              ...(form.ownApp && form.clientId.trim() ? { client_id: form.clientId.trim() } : {}),
              ...(form.ownApp && form.clientSecret ? { client_secret: form.clientSecret } : {}),
            },
          }),
        );
        if (popup) popup.location.href = started.authorize_url;
        else window.location.assign(started.authorize_url); // a blocked popup: this tab instead
        return started;
      } catch (error) {
        popup?.close();
        throw error;
      }
    },
    onSuccess: (started) => {
      setRedirect(started.redirect_uri);
      set({ grantId: started.grant_id, clientSecret: "" });
    },
    onError: (error) => {
      if (fieldErrorType(error, "client_id") === "client_required") set({ ownApp: true });
    },
  });
  const key = ["plugin-sign-in", orgId, form.grantId] as const;
  const status = useQuery({
    queryKey: key,
    enabled: Boolean(form.grantId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/plugins/oauth/{grant_id}", {
          params: { path: { org_id: orgId, grant_id: form.grantId ?? "" } },
          signal,
        }),
      ),
    refetchInterval: (query) => {
      const current = query.state.data?.status;
      return current === "connected" || current === "failed" ? false : 1500;
    },
  });
  // The return page says when the person is back: look at once instead of at the next poll.
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return;
      const data = event.data as { type?: string } | null;
      if (data?.type === SIGN_IN_MESSAGE) void client.invalidateQueries({ queryKey: key });
    };
    window.addEventListener("message", onMessage);
    return () => {
      window.removeEventListener("message", onMessage);
    };
  });
  return {
    start: () => {
      start.mutate();
    },
    starting: start.isPending,
    error: start.error,
    status: status.data ?? null,
    redirect,
  };
}

function SignInPanel({
  connector,
  form,
  set,
  signIn,
  ready,
}: {
  connector: Connector;
  form: ConnectForm;
  set: (patch: Partial<ConnectForm>) => void;
  signIn: SignInState;
  ready: boolean;
}) {
  const state = signIn.status?.status;
  const needsApp = fieldErrorType(signIn.error, "client_id") === "client_required";
  return (
    <div className="space-y-3">
      {state === "connected" ? (
        <p
          role="status"
          className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200"
        >
          <Check aria-hidden="true" className="size-4" />
          Signed in to {connector === ANY_SERVER ? "the server" : connector.name}
          {signIn.status?.scope ? ` (${signIn.status.scope})` : ""}
        </p>
      ) : (
        <Button
          variant="outline"
          disabled={!ready || signIn.starting || state === "started" || state === "exchanging"}
          onClick={signIn.start}
        >
          {connector === ANY_SERVER ? (
            <LogIn aria-hidden="true" className="size-4" />
          ) : (
            <ConnectorMark connector={connector} className="size-5 rounded text-[9px]" />
          )}
          {signIn.starting
            ? "Opening…"
            : state === "started"
              ? "Waiting for the sign-in…"
              : state === "exchanging"
                ? "Finishing…"
                : `Sign in with ${connector === ANY_SERVER ? "the server" : connector.name}`}
        </Button>
      )}
      {state === "failed" ? (
        <p className="text-sm text-destructive">
          {signIn.status?.error ?? "The sign-in did not complete"}. Try again.
        </p>
      ) : null}
      {signIn.error && !needsApp ? <ProblemAlert error={signIn.error} /> : null}
      {needsApp || form.ownApp ? (
        <fieldset className="space-y-3 rounded-lg border border-border p-3">
          <legend className="px-1 text-sm font-medium">Your OAuth app</legend>
          <p className="text-sm text-muted-foreground">
            This service needs an app you register with it. Use this redirect URL:{" "}
            <code className="font-mono text-xs break-all">
              {signIn.redirect ?? `${window.location.origin}/api/v1/plugins/oauth/callback`}
            </code>
          </p>
          <Field label="Client ID">
            {(props) => (
              <Input
                {...props}
                value={form.clientId}
                autoComplete="off"
                onChange={(e) => {
                  set({ clientId: e.target.value, ownApp: true });
                }}
              />
            )}
          </Field>
          <Field label="Client secret (optional)" hint="Sealed; never shown again.">
            {(props) => (
              <Input
                {...props}
                type="password"
                autoComplete="off"
                value={form.clientSecret}
                onChange={(e) => {
                  set({ clientSecret: e.target.value, ownApp: true });
                }}
              />
            )}
          </Field>
        </fieldset>
      ) : (
        <button
          type="button"
          className="block text-sm text-muted-foreground underline-offset-2 hover:underline"
          onClick={() => {
            set({ ownApp: true });
          }}
        >
          Use my own OAuth app
        </button>
      )}
    </div>
  );
}

/* --- 3. Discover ---------------------------------------------------------------------------- */

function DiscoverStep({
  orgId,
  connector,
  form,
  discovery,
  onBack,
  onInstalled,
}: {
  orgId: string;
  connector: Connector;
  form: ConnectForm;
  discovery: Discovery;
  onBack: () => void;
  onInstalled: (plugin: Plugin) => Promise<void>;
}) {
  const [tools, setTools] = useState<Set<string>>(() => new Set(defaultTools(discovery)));
  const [roles, setRoles] = useState<Set<string>>(() => new Set(defaultRoles(discovery.roles)));
  const offerable = discovery.tools.filter((t) => t.offerable);
  const blocked = discovery.tools.length - offerable.length;
  const full = tools.size >= discovery.max_tools;
  const server = discovery.server.title || discovery.server.name || discovery.host;

  const install = useMutation({
    mutationFn: () => {
      const manifest = manifestOf({
        pluginId: pluginIdOf(form.name),
        url: form.url,
        description: `${form.name}: ${server}`,
        roles: [...roles],
        tools: discovery.tools.filter((t) => tools.has(t.name)).map((t) => t.name),
        server: discovery.server,
      });
      return call(
        api.POST("/api/v1/orgs/{org_id}/plugins", {
          params: { path: { org_id: orgId } },
          body: {
            manifest,
            ...(form.auth === "api_key" && form.token ? { token: form.token } : {}),
            ...(form.auth === "oauth" && form.grantId ? { oauth_grant_id: form.grantId } : {}),
          },
        }),
      );
    },
    onSuccess: onInstalled,
  });

  const toggle = (set: Set<string>, value: string, update: (next: Set<string>) => void) => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    update(next);
  };

  return (
    <>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
        <ul className="space-y-2 text-sm" aria-label="What the platform checked">
          <Checked>
            Connected to {server}
            {discovery.server.version ? ` ${discovery.server.version}` : ""}
          </Checked>
          <Checked>
            {discovery.tools.length} tool{discovery.tools.length === 1 ? "" : "s"} found
          </Checked>
          <Checked>Schemas read</Checked>
          <Checked warn={blocked > 0}>
            {blocked > 0
              ? `Scanned for prompt injection: ${String(blocked)} cannot be offered`
              : "Scanned for prompt injection"}
          </Checked>
        </ul>

        <section
          aria-labelledby="tools-title"
          className="overflow-hidden rounded-lg border border-border"
        >
          <header className="flex items-center justify-between border-b border-border bg-muted/40 px-4 py-2.5">
            <h3 id="tools-title" className="text-sm font-semibold">
              Tools
            </h3>
            <span className="text-sm text-muted-foreground tabular-nums">
              {tools.size}/{discovery.tools.length}
            </span>
          </header>
          <ul className="divide-y divide-border">
            {discovery.tools.map((tool) => {
              const badge = toolBadge(tool);
              const checked = tools.has(tool.name);
              const reason = tool.problem ?? tool.findings[0]?.description ?? null;
              return (
                <li key={tool.name}>
                  <label
                    className={cn(
                      "flex items-center gap-3 px-4 py-3 text-sm",
                      tool.offerable ? "cursor-pointer hover:bg-muted/40" : "opacity-80",
                    )}
                  >
                    <input
                      type="checkbox"
                      className="size-4 shrink-0 accent-[#2563EB]"
                      checked={checked}
                      disabled={!tool.offerable || (!checked && full)}
                      onChange={() => {
                        toggle(tools, tool.name, setTools);
                      }}
                    />
                    <span className="w-48 shrink-0 truncate font-mono text-[13px] max-sm:w-32">
                      {tool.name}
                    </span>
                    <span
                      className="min-w-0 flex-1 truncate text-muted-foreground"
                      title={tool.description}
                    >
                      {tool.description || "No description"}
                    </span>
                    <span
                      title={reason ?? undefined}
                      className={cn(
                        "shrink-0 rounded px-2 py-0.5 text-xs font-medium",
                        badge.tone === "ok" &&
                          "bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300",
                        badge.tone === "warn" &&
                          "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-200",
                        badge.tone === "fail" &&
                          "bg-rose-50 text-rose-700 dark:bg-rose-950 dark:text-rose-300",
                      )}
                    >
                      {badge.label}
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
          {full ? (
            <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
              One plugin offers at most {discovery.max_tools} tools.
            </p>
          ) : null}
        </section>

        <fieldset className="space-y-2">
          <legend className="text-sm font-semibold">Agents that get these tools</legend>
          <div className="flex flex-wrap gap-2">
            {discovery.roles.map((role) => {
              const on = roles.has(role);
              return (
                <button
                  key={role}
                  type="button"
                  aria-pressed={on}
                  className={cn(
                    "rounded-full border px-3 py-1 text-sm transition-colors",
                    on
                      ? "border-foreground/70 bg-foreground text-background"
                      : "border-border text-muted-foreground hover:text-foreground",
                  )}
                  onClick={() => {
                    toggle(roles, role, setRoles);
                  }}
                >
                  {roleInfo(role).name}
                </button>
              );
            })}
          </div>
        </fieldset>
        {install.error ? <ProblemAlert error={install.error} /> : null}
      </div>
      <Footer onBack={onBack}>
        <span className="text-sm text-muted-foreground max-sm:hidden">
          {connector === ANY_SERVER ? "" : `${connector.name} · `}
          {tools.size} tool{tools.size === 1 ? "" : "s"} · {roles.size} role
          {roles.size === 1 ? "" : "s"}
        </span>
        <Button
          className={primary}
          disabled={tools.size === 0 || roles.size === 0 || install.isPending}
          onClick={() => {
            install.mutate();
          }}
        >
          {install.isPending ? "Adding…" : "Add to organization"}
          <ArrowRight aria-hidden="true" className="size-4" />
        </Button>
      </Footer>
    </>
  );
}

function Checked({ children, warn = false }: { children: ReactNode; warn?: boolean }) {
  return (
    <li className="flex items-center gap-2.5">
      <span
        className={cn(
          "flex size-5 items-center justify-center rounded-full",
          warn
            ? "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300"
            : "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300",
        )}
      >
        {warn ? (
          <CircleAlert aria-hidden="true" className="size-3.5" />
        ) : (
          <Check aria-hidden="true" className="size-3.5" />
        )}
      </span>
      {children}
    </li>
  );
}

/* --- 4. Done -------------------------------------------------------------------------------- */

function DoneStep({
  orgId,
  plugin,
  onClose,
}: {
  orgId: string;
  plugin: Plugin;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const { verdict } = scanOf(plugin);
  const [acknowledged, setAcknowledged] = useState(false);
  const activate = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/plugins/{plugin_id}/activate", {
          params: { path: { org_id: orgId, plugin_id: plugin.id } },
          body: { acknowledge_warnings: acknowledged },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: ["plugins", orgId] }),
  });
  const on = activate.isSuccess;
  return (
    <>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-8 text-center">
        <span className="mx-auto flex size-12 items-center justify-center rounded-full bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
          <Check aria-hidden="true" className="size-6" />
        </span>
        <div>
          <h3 className="text-lg font-semibold">
            {on ? `${plugin.name} is on` : `${plugin.name} v${String(plugin.version)} is installed`}
          </h3>
          <p className="mt-1 text-sm text-muted-foreground">
            {plugin.status === "blocked"
              ? "The injection check blocked this version: it can never be switched on."
              : on
                ? "Agents with the chosen roles can call its tools from their next task."
                : "Agents do not see it until you switch it on."}
          </p>
        </div>
        <ul className="mx-auto flex max-w-xl flex-wrap justify-center gap-1.5" aria-label="Tools">
          {plugin.tools.map((tool) => (
            <li key={tool} className="rounded bg-muted px-2 py-0.5 font-mono text-xs">
              {tool}
            </li>
          ))}
        </ul>
        {verdict === "warning" && !on && plugin.status === "scanned" ? (
          <label className="mx-auto flex max-w-md items-start gap-2 text-left text-sm">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={acknowledged}
              onChange={(e) => {
                setAcknowledged(e.target.checked);
              }}
            />
            The scan found warnings. I have read them and want agents to use these tools.
          </label>
        ) : null}
        {activate.error ? <ProblemAlert error={activate.error} /> : null}
      </div>
      <Footer>
        {on || plugin.status !== "scanned" ? (
          <Button className={primary} onClick={onClose}>
            Done
          </Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Not now
            </Button>
            <Button
              className={primary}
              disabled={activate.isPending || (verdict === "warning" && !acknowledged)}
              onClick={() => {
                activate.mutate();
              }}
            >
              {activate.isPending ? "Switching on…" : "Switch on for agents"}
            </Button>
          </>
        )}
      </Footer>
    </>
  );
}
