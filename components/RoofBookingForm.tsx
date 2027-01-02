"use client";

import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";
import { AlertCircle, CheckCircle, Loader2 } from "lucide-react";
import { track } from "@vercel/analytics";
import type { House } from "@/lib/roofLookup";
import { FLAT_MATERIAL_ID, formatPrice, splitLabel, type PricedRoof, type SecondMaterialInput } from "@/lib/roofPricing";
import { PRICING } from "@/lib/roofPricingConfig";
import { PHONE_DISPLAY, PHONE_TEL } from "@/lib/site";
import { ctaButton } from "@/lib/ui";

const fieldCls =
  "w-full px-4 py-3 rounded-lg border border-slate-400 bg-white text-slate-900 " +
  "placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-trust-600 " +
  "focus:border-transparent transition text-base disabled:opacity-50 disabled:cursor-not-allowed";
const labelCls = "block text-sm font-medium text-slate-700 mb-1.5";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/** The next eight Mondays, starting at least ten days out so a date can actually be arranged. */
function upcomingWeeks(): string[] {
  const d = new Date();
  d.setDate(d.getDate() + 10);
  while (d.getDay() !== 1) d.setDate(d.getDate() + 1);
  const out: string[] = [];
  for (let i = 0; i < 8; i++) {
    out.push(`Week of ${d.toLocaleDateString("en-CA", { month: "long", day: "numeric", year: "numeric" })}`);
    d.setDate(d.getDate() + 7);
  }
  return out;
}

type Status = "idle" | "loading" | "success" | "error";

/**
 * Booking request shown after the instant price. "booking" carries the price
 * the homeowner saw; "visit" is for roofs we could not price (low confidence
 * or an unusual size) and asks for a free measuring visit instead. A roof that
 * is all flat is booked as flat membrane: there is no material to choose.
 */
export default function RoofBookingForm({
  mode,
  house,
  price,
  materialId,
  onMaterialChange,
  second = null,
  page,
  startedAt,
  onCancel,
}: {
  mode: "booking" | "visit";
  house: House;
  price: PricedRoof | null;
  materialId: string;
  onMaterialChange: (id: string) => void;
  /** Part of the sloped roof in a second material, as the person typed it; already in the price shown */
  second?: SecondMaterialInput | null;
  page: string;
  /** When the address box first appeared — the API rejects submissions faster than a person could type */
  startedAt: number;
  onCancel: () => void;
}) {
  const uid = useId();
  const id = (name: string) => `${uid}-${name}`;
  const weeks = useMemo(upcomingWeeks, []);
  const [fields, setFields] = useState({ name: "", phone: "", email: "", preferredWeek: "" });
  const [consent, setConsent] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [errorMsg, setErrorMsg] = useState("");
  const [firstName, setFirstName] = useState("");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const doneRef = useRef<HTMLHeadingElement>(null);
  const isLoading = status === "loading";
  const flatOnly = mode === "booking" && price?.roofKind === "flat";

  // Move focus into the form when it opens, and to the confirmation when it is sent
  useEffect(() => {
    headingRef.current?.focus();
  }, []);
  useEffect(() => {
    if (status === "success") doneRef.current?.focus();
  }, [status]);

  function handleChange(e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) {
    setFields((prev) => ({ ...prev, [e.target.name]: e.target.value }));
  }

  function fail(message: string, focusId?: string) {
    setStatus("error");
    setErrorMsg(message);
    if (focusId) document.getElementById(id(focusId))?.focus();
  }

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const website = new FormData(e.currentTarget).get("website");

    if (fields.phone.replace(/\D/g, "").length < 10) return fail("Please enter a phone number with its area code.", "phone");
    if (!EMAIL_RE.test(fields.email)) return fail("Please enter a valid email address.", "email");

    setStatus("loading");
    setErrorMsg("");

    let res: Response;
    try {
      res = await fetch("/api/book-roof", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          kind: mode,
          ...fields,
          material: materialId,
          second: mode === "booking" ? second : null,
          consent,
          address: house.address,
          city: house.street.city,
          roof: {
            squares: house.roof.squares,
            pitch12: house.roof.pitch12,
            facets: house.roof.facets,
            storeys: house.roof.storeys,
            conf: house.roof.conf,
            flatSquares: house.roof.flatSquares ?? 0,
          },
          priceShown: price ? { low: price.low, high: price.high, kind: price.kind } : null,
          page,
          website,
          elapsedMs: Date.now() - startedAt,
        }),
      });
    } catch {
      return fail(`We could not reach our server, so your request was not sent. Please try again, or call ${PHONE_DISPLAY}.`);
    }

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      return fail(data.error ?? `Your request was not sent. Please try again, or call ${PHONE_DISPLAY}.`);
    }

    track("roof_booking_submitted", { page, kind: mode, conf: house.roof.conf, material: materialId });
    setFirstName(fields.name.trim().split(/\s+/)[0] ?? "");
    setStatus("success");
  }

  /* ── Sent ───────────────────────────────────────────────────────── */
  if (status === "success") {
    return (
      <div className="rounded-xl border border-green-200 bg-green-50 p-5 sm:p-6">
        <div className="flex items-start gap-3">
          <CheckCircle className="w-6 h-6 text-green-700 shrink-0 mt-0.5" strokeWidth={2} aria-hidden />
          <div>
            <h4 ref={doneRef} tabIndex={-1} className="text-lg font-bold text-slate-900 mb-1 focus:outline-none">
              {mode === "booking" ? "Booking request received" : "Visit request received"}
            </h4>
            <p className="text-slate-700 text-sm leading-relaxed mb-3">
              Thank you{firstName ? `, ${firstName}` : ""}. Here is what happens next:
            </p>
            <ol className="list-decimal pl-5 space-y-1.5 text-sm text-slate-800 leading-relaxed">
              {mode === "booking" && price ? (
                <li>
                  We check your {price.kind === "firm" ? "price" : "estimate"} ({formatPrice(price)} + HST) and your preferred week with a
                  local roofer who carries liability insurance and WSIB coverage.
                </li>
              ) : (
                <li>We arrange a free visit with a local roofer who carries liability insurance and WSIB coverage, to measure your roof in person.</li>
              )}
              <li>We call or email you to confirm the {mode === "booking" ? "price and the date" : "time of the visit"}.</li>
              <li>Nothing has been charged, and nothing is final until you agree to the price and date in writing.</li>
            </ol>
            <p className="text-sm text-slate-700 mt-3">
              Questions? Call{" "}
              <a href={`tel:${PHONE_TEL}`} className="font-semibold text-trust-700 underline underline-offset-4">
                {PHONE_DISPLAY}
              </a>
              .
            </p>
          </div>
        </div>
      </div>
    );
  }

  /* ── Form ───────────────────────────────────────────────────────── */
  return (
    <div className="rounded-xl border border-trust-200 bg-trust-50 p-5 sm:p-6">
      <h4 ref={headingRef} tabIndex={-1} className="text-lg font-bold text-slate-900 mb-1 focus:outline-none">
        {mode === "booking" ? "Book this roof" : "Book a free roof visit"}
      </h4>
      <p className="text-sm text-slate-700 leading-relaxed mb-5">
        {mode === "booking"
          ? "This is a booking request. Nothing is charged online: we confirm the price and the date with you before anything is final."
          : "A roofer measures your roof in person and gives you a written quote. No cost and no obligation."}
      </p>

      <form onSubmit={handleSubmit} className="relative space-y-4">
        <div>
          <label htmlFor={id("name")} className={labelCls}>Full name</label>
          <input id={id("name")} name="name" type="text" autoComplete="name" required maxLength={200} value={fields.name} onChange={handleChange} disabled={isLoading} className={fieldCls} />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label htmlFor={id("phone")} className={labelCls}>Phone</label>
            <input id={id("phone")} name="phone" type="tel" autoComplete="tel" inputMode="tel" required maxLength={40} value={fields.phone} onChange={handleChange} disabled={isLoading} className={fieldCls} />
          </div>
          <div>
            <label htmlFor={id("email")} className={labelCls}>Email</label>
            <input id={id("email")} name="email" type="email" autoComplete="email" required maxLength={200} value={fields.email} onChange={handleChange} disabled={isLoading} className={fieldCls} />
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label htmlFor={id("week")} className={labelCls}>Preferred week</label>
            <select id={id("week")} name="preferredWeek" required value={fields.preferredWeek} onChange={handleChange} disabled={isLoading} className={fieldCls}>
              <option value="" disabled>Choose a week</option>
              <option value="As soon as possible">As soon as possible</option>
              {weeks.map((w) => (
                <option key={w} value={w}>{w}</option>
              ))}
              <option value="Flexible">I&apos;m flexible</option>
            </select>
          </div>
          <div>
            <label htmlFor={id("material")} className={labelCls}>
              {mode === "booking" && second ? "Main material" : price?.roofKind === "part_flat" ? "Material for the sloped part" : "Roofing material"}
            </label>
            {flatOnly ? (
              <select id={id("material")} name="material" value={FLAT_MATERIAL_ID} disabled className={fieldCls}>
                <option value={FLAT_MATERIAL_ID}>{PRICING.flat?.label ?? "Flat roof membrane"}</option>
              </select>
            ) : (
              <select id={id("material")} name="material" value={materialId} onChange={(e) => onMaterialChange(e.target.value)} disabled={isLoading} className={fieldCls}>
                {mode === "visit" && <option value="unsure">Not sure yet</option>}
                {PRICING.materials.map((m) => (
                  <option key={m.id} value={m.id}>{splitLabel(m.label).name}</option>
                ))}
              </select>
            )}
          </div>
        </div>
        {mode === "booking" && second && (
          <p className="text-sm text-slate-700 leading-relaxed -mt-1">
            Plus {second.sqFt.toLocaleString("en-CA")} sq ft of the sloped roof in{" "}
            {splitLabel(PRICING.materials.find((m) => m.id === second.materialId)?.label ?? "a second material").name.toLowerCase()}, as you entered above.
          </p>
        )}
        <p className="text-xs text-slate-600 leading-relaxed -mt-1">
          The week is a request, not a confirmed date. Shingle work needs dry weather above about 5°C.
        </p>

        <div className="flex items-start gap-3">
          <input
            id={id("consent")}
            type="checkbox"
            required
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
            disabled={isLoading}
            className="mt-1 w-5 h-5 shrink-0 rounded border-slate-400 accent-trust-700"
          />
          <label htmlFor={id("consent")} className="text-sm text-slate-700 leading-relaxed">
            I agree that LocalRoofer.ca may contact me by phone, text or email about this roof, and may share these details with one local roofer for this job.
          </label>
        </div>

        {status === "error" && (
          <div role="alert" className="flex items-start gap-3 bg-red-50 border border-red-200 text-red-800 rounded-xl px-4 py-3 text-sm">
            <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={2} aria-hidden />
            <span>{errorMsg}</span>
          </div>
        )}

        <div className="flex flex-col sm:flex-row gap-3 pt-1">
          <button type="submit" disabled={isLoading} className={`${ctaButton} flex-1 cursor-pointer disabled:opacity-70 disabled:cursor-not-allowed`}>
            {isLoading ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" aria-hidden />
                Sending…
              </>
            ) : mode === "booking" ? (
              "Send booking request"
            ) : (
              "Request a free visit"
            )}
          </button>
          <button
            type="button"
            onClick={onCancel}
            disabled={isLoading}
            className="inline-flex items-center justify-center px-5 py-3 rounded-lg text-base font-semibold text-trust-700 hover:bg-white transition-colors cursor-pointer"
          >
            Not now
          </button>
        </div>

        {/* Honeypot — hidden from people, bots tend to fill it in */}
        <div aria-hidden className="absolute -left-[9999px] w-px h-px overflow-hidden">
          <label htmlFor={id("website")}>Website</label>
          <input id={id("website")} name="website" type="text" tabIndex={-1} autoComplete="off" defaultValue="" />
        </div>
      </form>
    </div>
  );
}
