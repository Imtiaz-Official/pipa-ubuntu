import { AlertCircle, CheckCircle2, Eye, EyeOff, Globe, UserCheck, Wifi } from "lucide-react";
import { useState } from "react";
import { FirstBootConfig } from "../types";
import { StudioCheckbox, StudioSelect } from "./StudioControls";

const USERNAME_RE = /^[a-z_][a-z0-9_-]{0,31}$/;
const HOSTNAME_RE = /^[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}$/;

const COMMON_TIMEZONES = [
  "UTC",
  "Asia/Dhaka",
  "Asia/Kolkata",
  "Asia/Karachi",
  "Asia/Shanghai",
  "Asia/Tokyo",
  "Asia/Seoul",
  "Asia/Singapore",
  "Asia/Bangkok",
  "Asia/Dubai",
  "Europe/London",
  "Europe/Berlin",
  "Europe/Paris",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "Australia/Sydney",
];

interface Props {
  config: FirstBootConfig;
  detectedTimezone: string;
  hasInstallerBoot: boolean;
  busy: boolean;
  onChange: (cfg: FirstBootConfig) => void;
  onProvisionExisting: () => void;
}

export function StepAccount({
  config,
  detectedTimezone,
  hasInstallerBoot,
  busy,
  onChange,
  onProvisionExisting,
}: Props) {
  const [showUserPass, setShowUserPass] = useState(true);
  const [showRootPass, setShowRootPass] = useState(false);
  const [showWifiPass, setShowWifiPass] = useState(false);

  const tzOptions = Array.from(new Set([detectedTimezone, ...COMMON_TIMEZONES].filter(Boolean)));
  const set = <K extends keyof FirstBootConfig>(k: K, v: FirstBootConfig[K]) =>
    onChange({ ...config, [k]: v });

  const usernameValid = USERNAME_RE.test(config.username);
  const passwordValid = config.password.length > 0;
  const hostnameValid = HOSTNAME_RE.test(config.hostname);
  const allValid = usernameValid && passwordValid && hostnameValid;

  return (
    <div className="space-y-4">
      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2 pb-3 border-b border-[#1F232C]">
          <div>
            <h3 className="text-sm font-semibold text-[#F3F4F6]">First-Boot Account &amp; Network</h3>
            <p className="text-xs text-[#9CA3AF] mt-0.5">
              Written to <code className="font-mono text-[#E5E7EB]">/etc/pipa-firstboot.env</code>, applied once on boot (account, hostname, timezone, auto-login, Wi-Fi, <code className="font-mono text-[#E5E7EB]">resize2fs</code>), then removed.
            </p>
          </div>
          <span className="text-xs font-mono text-[#6B7280] shrink-0">
            {config.username || "user"}@{config.hostname || "pipa-ubuntu"}
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
          <div className="space-y-1.5">
            <label htmlFor="pipa-username" className="block text-xs font-medium text-[#9CA3AF]">
              Linux Username
            </label>
            <input
              id="pipa-username"
              type="text"
              value={config.username}
              onChange={(e) => set("username", e.target.value)}
              className={`w-full rounded-lg bg-[#0D0F13] border px-3 py-2 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none transition-colors ${
                usernameValid ? "border-[#222630] focus:border-[#2F81F7]" : "border-[#EF4444]/70 focus:border-[#EF4444]"
              }`}
            />
            {!usernameValid && (
              <p className="text-[11px] text-[#FCA5A5] flex items-center gap-1">
                <AlertCircle className="w-3 h-3 shrink-0" />
                Use lowercase a-z, 0-9, &apos;_&apos; or &apos;-&apos;, starting with a lowercase letter.
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="pipa-hostname" className="block text-xs font-medium text-[#9CA3AF]">
              Hostname
            </label>
            <input
              id="pipa-hostname"
              type="text"
              value={config.hostname}
              onChange={(e) => set("hostname", e.target.value)}
              className={`w-full rounded-lg bg-[#0D0F13] border px-3 py-2 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none transition-colors ${
                hostnameValid ? "border-[#222630] focus:border-[#2F81F7]" : "border-[#EF4444]/70 focus:border-[#EF4444]"
              }`}
            />
            {!hostnameValid && (
              <p className="text-[11px] text-[#FCA5A5] flex items-center gap-1">
                <AlertCircle className="w-3 h-3 shrink-0" />
                Use letters, digits, &apos;-&apos; or &apos;.&apos;.
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="pipa-user-pass" className="block text-xs font-medium text-[#9CA3AF]">
              User Password
            </label>
            <div className="relative">
              <input
                id="pipa-user-pass"
                type={showUserPass ? "text" : "password"}
                value={config.password}
                onChange={(e) => set("password", e.target.value)}
                className={`w-full rounded-lg bg-[#0D0F13] border pl-3 pr-9 py-2 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none transition-colors ${
                  passwordValid ? "border-[#222630] focus:border-[#2F81F7]" : "border-[#EF4444]/70 focus:border-[#EF4444]"
                }`}
              />
              <button
                type="button"
                onClick={() => setShowUserPass((v) => !v)}
                title={showUserPass ? "Hide user password" : "Show user password"}
                aria-label="Toggle user password visibility"
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-md text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors cursor-pointer"
              >
                {showUserPass ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
            </div>
            {!passwordValid && (
              <p className="text-[11px] text-[#FCA5A5] flex items-center gap-1">
                <AlertCircle className="w-3 h-3 shrink-0" />
                Password cannot be empty.
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="pipa-root-pass" className="block text-xs font-medium text-[#9CA3AF]">
              Root Password
            </label>
            <div className="relative">
              <input
                id="pipa-root-pass"
                type={showRootPass ? "text" : "password"}
                value={config.rootPassword}
                onChange={(e) => set("rootPassword", e.target.value)}
                className="w-full rounded-lg bg-[#0D0F13] border border-[#222630] pl-3 pr-9 py-2 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7] transition-colors"
              />
              <button
                type="button"
                onClick={() => setShowRootPass((v) => !v)}
                title={showRootPass ? "Hide root password" : "Show root password"}
                aria-label="Toggle root password visibility"
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-md text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors cursor-pointer"
              >
                {showRootPass ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-[#9CA3AF] inline-flex items-center gap-1.5">
                <Globe className="w-3.5 h-3.5 text-[#6B7280]" />
                Timezone
              </span>
              {detectedTimezone && detectedTimezone !== "UTC" && (
                <span className="text-[11px] text-emerald-400">PC detected</span>
              )}
            </div>
            <StudioSelect
              value={config.timezone}
              onChange={(tz) => set("timezone", tz)}
              options={tzOptions.map((tz) => ({
                value: tz,
                label: tz,
                badge: tz === detectedTimezone && tz !== "UTC" ? "Auto" : undefined,
              }))}
            />
          </div>

          <div className="flex items-end pb-2">
            <StudioCheckbox
              checked={config.autologin}
              onChange={(v) => set("autologin", v)}
              label="Enable GNOME Automatic Login on Boot"
            />
          </div>
        </div>

        <div className="pt-4 border-t border-[#1F232C] grid grid-cols-1 sm:grid-cols-2 gap-3.5">
          <div className="space-y-1.5">
            <label htmlFor="pipa-wifi-ssid" className="flex items-center gap-1.5 text-xs font-medium text-[#9CA3AF]">
              <Wifi className="w-3.5 h-3.5 text-[#6B7280]" />
              Wi-Fi SSID (optional)
            </label>
            <input
              id="pipa-wifi-ssid"
              type="text"
              value={config.wifiSsid}
              placeholder="Leave blank to set up in GNOME"
              onChange={(e) => set("wifiSsid", e.target.value)}
              className="w-full rounded-lg bg-[#0D0F13] border border-[#222630] px-3 py-2 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7] transition-colors"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="pipa-wifi-pass" className="block text-xs font-medium text-[#9CA3AF]">
              Wi-Fi Password
            </label>
            <div className="relative">
              <input
                id="pipa-wifi-pass"
                type={showWifiPass ? "text" : "password"}
                value={config.wifiPass}
                onChange={(e) => set("wifiPass", e.target.value)}
                className="w-full rounded-lg bg-[#0D0F13] border border-[#222630] pl-3 pr-9 py-2 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7] transition-colors"
              />
              <button
                type="button"
                onClick={() => setShowWifiPass((v) => !v)}
                title={showWifiPass ? "Hide Wi-Fi password" : "Show Wi-Fi password"}
                aria-label="Toggle Wi-Fi password visibility"
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded-md text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors cursor-pointer"
              >
                {showWifiPass ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
            </div>
          </div>
        </div>
      </section>

      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h4 className="text-sm font-medium text-[#F3F4F6] flex items-center gap-2">
            {allValid ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
            ) : (
              <UserCheck className="w-4 h-4 text-[#2F81F7] shrink-0" />
            )}
            Apply to Existing Ubuntu Install (Optional)
          </h4>
          <p className="text-xs text-[#9CA3AF] mt-0.5">
            {hasInstallerBoot
              ? "Already have Ubuntu flashed as user/147147? Write this account, password, timezone & Wi-Fi directly onto the existing linux partition without erasing files."
              : "Select pipa-installer-boot.img in Step 1 to update account/password on an existing Ubuntu install without reflashing."}
          </p>
        </div>
        <button
          type="button"
          onClick={onProvisionExisting}
          disabled={busy || !hasInstallerBoot || !allValid}
          className="px-3.5 py-2 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer shrink-0"
        >
          <UserCheck className="w-3.5 h-3.5 text-[#2F81F7]" />
          Apply Without Reflashing
        </button>
      </section>
    </div>
  );
}
