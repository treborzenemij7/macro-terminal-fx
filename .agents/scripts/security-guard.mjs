#!/usr/bin/env node
/**
 * Antigravity PreToolUse Security Gate — macro-terminal-fx
 * Includes Telegram bot token detection and Cloudflare Worker deploy HITL guard.
 */

import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const AUDIT_LOG = path.resolve(__dirname, "..", "logs", "security-gate-audit.jsonl");

const DESTRUCTIVE_COMMAND_PATTERNS = [
  { id: "rm-rf-root-or-home", re: /\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|--recursive\s+--force|--force\s+--recursive)\b/i, reason: "Blocked destructive recursive delete (rm -rf)." },
  { id: "powershell-remove-item-force", re: /\bRemove-Item\b[^\n]*-(?:Recurse|Force)\b[^\n]*-(?:Force|Recurse)\b/i, reason: "Blocked destructive PowerShell Remove-Item -Recurse -Force." },
  { id: "disk-wipe-mkfs-dd", re: /\b(?:mkfs(?:\.[a-z0-9]+)?|wipefs|shred|dd\s+if=.*of=\/dev\/)\b/i, reason: "Blocked low-level disk/filesystem wipe command." },
  { id: "chmod-777-recursive", re: /\bchmod\s+-R\s+777\b/i, reason: "Blocked overly permissive recursive chmod -R 777." },
  { id: "git-force-push", re: /\bgit\s+push\b[^\n]*(?:\s--force\b|\s-f\b|\s--force-with-lease\b)/i, reason: "Blocked force git push to prevent remote history overwrite." },
  { id: "git-reset-hard-or-clean", re: /\bgit\s+(?:reset\s+--hard|clean\s+-[a-zA-Z]*f[a-zA-Z]*d|clean\s+-[a-zA-Z]*d[a-zA-Z]*f)\b/i, reason: "Blocked destructive git reset --hard / git clean -fd." },
  { id: "sql-drop-truncate", re: /\b(?:DROP\s+(?:DATABASE|TABLE|SCHEMA)|TRUNCATE\s+TABLE)\b/i, reason: "Blocked destructive SQL DROP/TRUNCATE statement." },
];

const REMOTE_PIPE_PATTERNS = [
  { id: "curl-wget-pipe-shell", re: /\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da|a)?sh\b/i, reason: "Blocked unreviewed remote pipe-to-shell installer (curl/wget | sh)." },
  { id: "powershell-irm-iex", re: /\b(?:irm|Invoke-RestMethod|iwr|Invoke-WebRequest)\b[^\n|]*\|\s*(?:iex|Invoke-Expression)\b/i, reason: "Blocked unreviewed PowerShell remote execution (irm | iex)." },
  { id: "powershell-scriptblock-irm", re: /\[scriptblock\]::Create\(\s*\(\s*(?:irm|Invoke-RestMethod)\b/i, reason: "Blocked dynamic PowerShell scriptblock execution from remote URL." },
];

const SAFE_ENV_SUFFIXES = [".env.example", ".env.sample", ".env.template", ".env.schema"];

const SENSITIVE_PATH_PATTERNS = [
  { id: "dotenv-file", re: /(?:^|[\\/])\.env(?:\.[a-zA-Z0-9_-]+)?$/i },
  { id: "dev-vars-file", re: /(?:^|[\\/])\.dev\.vars(?:\.[a-zA-Z0-9_-]+)?$/i },
  { id: "ssh-dir", re: /(?:^|[\\/])\.ssh(?:[\\/]|$)/i },
  { id: "aws-creds", re: /(?:^|[\\/])\.aws[\\/](?:credentials|config)/i },
  { id: "antigravity-tokens", re: /[\\/]opt[\\/]antigravity[\\/]tokens(?:[\\/]|$)/i },
  { id: "agentmemory-secret", re: /(?:^|[\\/])\.agentmemory[\\/](?:secret|\.env)$/i },
  { id: "openviking-conf", re: /(?:^|[\\/])\.openviking[\\/]ov(?:cli)?\.conf$/i },
  { id: "private-key-ext", re: /\.(?:pem|key|p12|pfx|jks|kdbx)$/i },
  { id: "gcp-service-account", re: /(?:^|[\\/])(?:service[-_]?account|credentials|adc)\.json$/i },
];

const SHELL_SENSITIVE_READ_PATTERNS = [
  { id: "shell-env-dump", re: /(?:^|[;&|]\s*)(?:printenv|env|export\s+-p)\s*(?:$|[;&|])/i, reason: "Blocked full environment variable dump (printenv/env)." },
  { id: "shell-secret-file-access", re: /(?:^|[\s"'=])(?:[^\s"'=]*[\\/])?(?:\.env(?:\.(?!example\b|sample\b|template\b|schema\b)[a-zA-Z0-9_-]+)?|\.dev\.vars|\.ssh\/|\.aws\/credentials|opt\/antigravity\/tokens|\.openviking\/ov(?:cli)?\.conf|\.agentmemory\/secret)(?:$|[\s"'/])/i, reason: "Blocked shell access to sensitive .env / .dev.vars / credential path." },
  { id: "gh-auth-token-print", re: /\bgh\s+auth\s+token\b/i, reason: "Blocked printing GitHub auth token." },
];

const SECRET_VALUE_PATTERNS = [
  { id: "telegram-bot-token", re: /\b\d{8,10}:[A-Za-z0-9_-]{35}\b/ },
  { id: "aws-access-key", re: /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/ },
  { id: "github-pat", re: /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b/ },
  { id: "github-fine-pat", re: /\bgithub_pat_[A-Za-z0-9_]{22,}\b/ },
  { id: "openai-anthropic-key", re: /\bsk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_-]{24,}\b/ },
  { id: "google-api-key", re: /\bAIza[0-9A-Za-z_-]{35}\b/ },
  { id: "private-key-pem", re: /-----BEGIN\s+(?:RSA|EC|OPENSSH|DSA|PGP)?\s*PRIVATE KEY-----/ },
  { id: "db-url-creds", re: /\b(?:postgres|postgresql|mysql|mongodb(?:\+srv)?|redis):\/\/[^:\s]+:[^@\s]+@[^\s]+/i },
];

const HIGH_IMPACT_COMMAND_PATTERNS = [
  { id: "cloudflare-worker-deploy", re: /\b(?:wrangler|cf)\s+(?:deploy|publish|secret\s+put)\b/i, reason: "Production Cloudflare Worker deploy/secret mutation requires explicit human confirmation." },
  { id: "privilege-escalation", re: /\b(?:sudo|chmod|chown)\b/i, reason: "High-impact permission or privilege command requires explicit human confirmation." },
  { id: "cloud-iam-billing-delete", re: /\b(?:gcloud|aws|terraform)\b[^\n]*\b(?:add-iam-policy-binding|set-iam-policy|delete|destroy|billing)\b/i, reason: "High-impact cloud IAM/billing/delete operation requires explicit human confirmation." },
];

function isSafeEnvTemplate(filePath) {
  const lower = String(filePath || "").toLowerCase();
  return SAFE_ENV_SUFFIXES.some((suffix) => lower.endsWith(suffix));
}
function matchSensitivePath(filePath) {
  if (!filePath || typeof filePath !== "string") return null;
  if (isSafeEnvTemplate(filePath)) return null;
  for (const rule of SENSITIVE_PATH_PATTERNS) if (rule.re.test(filePath)) return rule.id;
  return null;
}
function collectStrings(value, out = []) {
  if (typeof value === "string") out.push(value);
  else if (Array.isArray(value)) for (const item of value) collectStrings(item, out);
  else if (value && typeof value === "object") for (const v of Object.values(value)) collectStrings(v, out);
  return out;
}
function writeAuditLog(toolName, args, decision, ruleId) {
  try {
    fs.mkdirSync(path.dirname(AUDIT_LOG), { recursive: true });
    const argsHash = crypto.createHash("sha256").update(JSON.stringify(args || {})).digest("hex").slice(0, 16);
    fs.appendFileSync(AUDIT_LOG, JSON.stringify({ ts: new Date().toISOString(), tool: toolName || "unknown", argsSha256: argsHash, decision, ruleId: ruleId || "allowlist-pass", atlas: "AML.T0053" }) + "\n", "utf8");
  } catch {}
}
function emit(decision, reason, toolName, args, ruleId) {
  writeAuditLog(toolName, args, decision, ruleId);
  process.stdout.write(JSON.stringify(reason ? { decision, reason } : { decision }) + "\n");
  process.exit(0);
}
function evaluate(input) {
  const toolCall = input?.toolCall || {};
  const toolName = String(toolCall.name || "");
  const args = toolCall.args || {};

  if (toolName === "run_command" || toolName === "call_mcp_tool") {
    for (const str of collectStrings(args)) {
      for (const secretRule of SECRET_VALUE_PATTERNS) {
        if (secretRule.re.test(str)) return emit("deny", `Blocked potential secret exposure (${secretRule.id}) in ${toolName} arguments.`, toolName, args, secretRule.id);
      }
    }
  }
  if (["view_file", "write_to_file", "replace_file_content"].includes(toolName)) {
    const hit = matchSensitivePath(args.AbsolutePath || args.TargetFile || args.path || "");
    if (hit) {
      if (toolName === "view_file") return emit("deny", `Blocked reading sensitive credential/env path (${hit}).`, toolName, args, `read-${hit}`);
      return emit("force_ask", `Modifying sensitive file (${hit}) requires explicit human confirmation.`, toolName, args, `write-${hit}`);
    }
  }
  if (toolName === "run_command") {
    const cmd = String(args.CommandLine || "");
    for (const rule of DESTRUCTIVE_COMMAND_PATTERNS) if (rule.re.test(cmd)) return emit("deny", `${rule.reason} [${rule.id}]`, toolName, args, rule.id);
    for (const rule of REMOTE_PIPE_PATTERNS) if (rule.re.test(cmd)) return emit("deny", `${rule.reason} [${rule.id}]`, toolName, args, rule.id);
    for (const rule of SHELL_SENSITIVE_READ_PATTERNS) if (rule.re.test(cmd)) return emit("deny", `${rule.reason} [${rule.id}]`, toolName, args, rule.id);
    for (const rule of HIGH_IMPACT_COMMAND_PATTERNS) if (rule.re.test(cmd)) return emit("force_ask", `${rule.reason} [${rule.id}]`, toolName, args, rule.id);
  }
  return emit("allow", "", toolName, args, "allow");
}
let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { raw += chunk; });
process.stdin.on("end", () => {
  try { evaluate(raw.trim() ? JSON.parse(raw) : {}); }
  catch { emit("force_ask", "Security gate received malformed hook payload; requiring explicit human confirmation.", "unknown", {}, "malformed-payload"); }
});
