"use client";

import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { ArrowRight, Info, Loader2, MapPin, Search } from "lucide-react";
import { track } from "@vercel/analytics";
import {
  addressIsApproximate, createRoofLookup, describeSurvey, surveyAgeNote,
  type FetchJson, type FindResult, type House, type RoofMeta, type Street, type Suggestion,
  airPhoto,
} from "@/lib/roofLookup";
import {
  FLAT_MATERIAL_ID, FLAT_PITCH12, MIN_MAIN_SQFT, describePitch, explainPrice, flatSentence, formatCad, formatLineRange, formatPitch, formatPrice,
  formatSquares, formatSquaresAsSqFt, formatStoreys, hasFlatPart, maxSecondSqFt, noPriceReason, parseSqFt, perSquareWordsToSqFt, priceAllMaterials,
  priceBreakdown, secondMaterialErrorWords, splitLabel, splitRoof,
  type PriceBreakdown, type PricedRoof, type SecondMaterialInput,
} from "@/lib/roofPricing";
import { PRICING } from "@/lib/roofPricingConfig";
import { FIRM_PRICE_ENABLED } from "@/lib/site";
import { PREFILL_ADDRESS_EVENT, ctaButton, outlineButton } from "@/lib/ui";
import RoofBookingForm from "@/components/RoofBookingForm";

const fetchRoofJson: FetchJson = async (path) => {
  const res = await fetch(`/roofs/${path}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`roofs/${path}: ${res.status}`);
  return res.json();
};

type View =
  | { type: "idle" }
  | { type: "house"; house: House }
  | { type: "choose"; options: Suggestion[]; reason?: "places" | "postal"; postal?: string }
  | { type: "no_number"; street: Street }
  | { type: "number_missing"; street: Street; number: string; nearby: House[] }
  | { type: "not_covered" }
  | { type: "error" };

function coverageWords(meta: RoofMeta | null): string {
  return (meta?.coverage ?? "").replace(/^trial:\s*/i, "").replace(/\.$/, "");
}

/* ═══════════════════════════════════════════════════════════════════ */
/**
 * The address box: type an address, pick a suggestion, see the measured roof,
 * a price by material, what could change it, and book.
 *
 * Wording rules (do not loosen without the evidence): the number is an
 * "estimate" shown as a range unless FIRM_PRICE_ENABLED is on and the roof is
 * confidence 2 with no flat part; confidence 1 gets a wider range; a roof with
 * a flat part gets a wider range still, is told so in plain words, and is
 * never a firm price; a roof that is all flat shows a flat-membrane estimate
 * with no material choice; confidence 0 gets no price, only a free visit; the
 * survey year is always stated. Areas are in square feet (squares only as a
 * small note). A roof with more than one part shows the estimate part by part.
 * A second material on the sloped roof is the person's own figure, and the
 * page says so: the survey cannot tell what a roof is made of.
 */
export default function RoofPrice({
  meta,
  page,
  quoteHref = "#quote",
}: {
  /** meta.json read at build time; fetched in the browser when null */
  meta: RoofMeta | null;
  /** Which page this sits on, for analytics: "home", "service", "city" */
  page: string;
  /** Where the normal quote form is, for addresses we have not measured */
  quoteHref?: string;
}) {
  const uid = useId();
  const inputId = `${uid}-address`;
  const listId = `${uid}-suggestions`;
  const hintId = `${uid}-hint`;

  const lookup = useMemo(() => createRoofLookup(fetchRoofJson, meta), [meta]);
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<View>({ type: "idle" });

  const inputRef = useRef<HTMLInputElement>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  const typing = useRef<ReturnType<typeof setTimeout> | null>(null);
  const request = useRef(0);
  const [startedAt] = useState(() => Date.now());

  useEffect(() => () => { if (typing.current) clearTimeout(typing.current); }, []);

  // Bring a new answer into view and tell screen readers about it
  useEffect(() => {
    if (view.type === "idle" || view.type === "no_number") return;
    const el = resultRef.current;
    if (!el) return;
    el.focus({ preventScroll: true });
    const { top } = el.getBoundingClientRect();
    if (top < 0 || top > window.innerHeight * 0.55) {
      const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      el.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
    }
  }, [view]);

  function onType(value: string) {
    setQuery(value);
    setActive(-1);
    if (typing.current) clearTimeout(typing.current);
    const id = ++request.current;
    if (value.trim().length < 3) {
      setSuggestions([]);
      setOpen(false);
      return;
    }
    typing.current = setTimeout(async () => {
      try {
        const found = await lookup.suggest(value);
        if (id !== request.current) return;
        setSuggestions(found);
        setOpen(found.length > 0);
      } catch {
        /* suggestions are a convenience; the button still gives an answer */
      }
    }, 120);
  }

  function closeList() {
    request.current++;
    if (typing.current) clearTimeout(typing.current);
    setOpen(false);
    setActive(-1);
  }

  function showHouse(house: House) {
    setQuery(house.address);
    setSuggestions([]);
    closeList();
    const reason = noPriceReason(house.roof);
    track("roof_price_shown", { page, conf: house.roof.conf, priced: reason === null, flat: hasFlatPart(house.roof) });
    setView({ type: "house", house });
  }

  function showResult(result: FindResult) {
    switch (result.status) {
      case "found":
        return showHouse(result.house);
      case "choose":
        return setView({ type: "choose", options: result.options, reason: result.reason, postal: result.postal });
      case "no_number": {
        const street = result.street;
        setQuery(`${street.display}${street.city ? `, ${street.city}` : ""}`);
        setView({ type: "no_number", street });
        // Put the cursor where the house number goes
        requestAnimationFrame(() => {
          inputRef.current?.focus();
          inputRef.current?.setSelectionRange(0, 0);
        });
        return;
      }
      case "number_not_measured":
        track("roof_price_not_covered", { page, reason: "number" });
        return setView({ type: "number_missing", street: result.street, number: result.number, nearby: result.nearby });
      case "street_not_measured":
        track("roof_price_not_covered", { page, reason: "street" });
        return setView({ type: "not_covered" });
      case "empty":
        inputRef.current?.focus();
        return;
    }
  }

  async function run(text: string, via: "button" | "suggestion") {
    closeList();
    if (!text.trim()) {
      inputRef.current?.focus();
      return;
    }
    track("roof_price_lookup", { page, via });
    setBusy(true);
    try {
      showResult(await lookup.find(text));
    } catch {
      setView({ type: "error" });
    } finally {
      setBusy(false);
    }
  }

  function pick(s: Suggestion) {
    if (s.house) {
      track("roof_price_lookup", { page, via: "suggestion" });
      showHouse(s.house);
      return;
    }
    // Only the street is known: keep any number already typed and let find() explain
    const typedNumber = query.trim().match(/^\d+[a-z]?/i)?.[0] ?? "";
    run(`${typedNumber} ${s.label}`.trim(), "suggestion");
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (open && active >= 0 && suggestions[active]) pick(suggestions[active]);
    else run(query, "button");
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (suggestions.length === 0) return;
      e.preventDefault();
      if (!open) {
        setOpen(true);
        setActive(e.key === "ArrowDown" ? 0 : suggestions.length - 1);
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + suggestions.length + (i < 0 && step < 0 ? 1 : 0)) % suggestions.length);
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      closeList();
    }
  }

  function toQuoteForm() {
    window.dispatchEvent(new CustomEvent(PREFILL_ADDRESS_EVENT, { detail: { address: query.trim() } }));
  }

  function reset() {
    setView({ type: "idle" });
    setQuery("");
    setSuggestions([]);
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  const coverage = coverageWords(meta);
  const quoteLink = (
    <a href={quoteHref} onClick={toQuoteForm} className={`${ctaButton} w-full sm:w-auto`}>
      Get a free quote instead
      <ArrowRight className="w-5 h-5" aria-hidden />
    </a>
  );

  return (
    <div>
      {/* ── Address box ─────────────────────────────────────────── */}
      <form onSubmit={onSubmit} role="search" aria-label="Roof price by address">
        <label htmlFor={inputId} className="block text-sm font-semibold text-slate-800 mb-1.5">
          Your home address
        </label>
        <div className="relative">
          <MapPin className="absolute left-3.5 top-1/2 -translate-y-1/2 w-5 h-5 text-slate-500 pointer-events-none" aria-hidden />
          <input
            ref={inputRef}
            id={inputId}
            type="text"
            name="address"
            role="combobox"
            aria-expanded={open}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
            aria-describedby={hintId}
            autoComplete="off"
            autoCapitalize="words"
            spellCheck={false}
            enterKeyHint="search"
            placeholder="House number and street"
            value={query}
            onChange={(e) => onType(e.target.value)}
            onKeyDown={onKeyDown}
            onFocus={() => suggestions.length > 0 && view.type !== "house" && setOpen(true)}
            onBlur={() => setOpen(false)}
            className="w-full bg-white text-slate-900 text-base rounded-lg pl-11 pr-4 py-3.5 border border-slate-400 placeholder-slate-500 focus:outline-none focus:border-trust-600 focus:ring-2 focus:ring-trust-600/30 transition-colors"
          />
          <ul
            id={listId}
            role="listbox"
            aria-label="Matching addresses"
            hidden={!open}
            className="absolute z-30 left-0 right-0 top-full mt-1 bg-white border border-slate-300 rounded-lg shadow-lg overflow-hidden max-h-72 overflow-y-auto"
          >
            {suggestions.map((s, i) => (
              <li
                key={s.label}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === active}
                // mousedown would blur the input and close the list before the click lands
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(s)}
                onMouseEnter={() => setActive(i)}
                className={`flex items-center gap-3 px-4 py-3 text-base cursor-pointer ${i === active ? "bg-trust-50 text-trust-900" : "text-slate-900"}`}
              >
                <MapPin className="w-4 h-4 text-trust-700 shrink-0" aria-hidden />
                <span className="min-w-0">
                  <span className="block truncate font-medium">{s.label}</span>
                  {!s.house && s.note && <span className="block text-xs text-slate-600">{s.note}</span>}
                  {!s.house && <span className="block text-xs text-slate-600">Street measured — add your house number</span>}
                  {s.house && s.approx && <span className="block text-xs text-slate-600">Closest street we have measured</span>}
                </span>
              </li>
            ))}
          </ul>
        </div>

        <button type="submit" disabled={busy} className={`${ctaButton} w-full mt-3 cursor-pointer disabled:opacity-70`}>
          {busy ? <Loader2 className="w-5 h-5 animate-spin" aria-hidden /> : <Search className="w-5 h-5" aria-hidden />}
          {FIRM_PRICE_ENABLED ? "Show my roof price" : "Show my roof estimate"}
        </button>

        <p id={hintId} className="text-sm text-slate-600 leading-relaxed mt-3">
          {view.type === "no_number" ? (
            <span role="status" className="font-semibold text-trust-900">
              We have measured {view.street.display}. Add your house number in front of the street name.
            </span>
          ) : (
            <>
              Free, and no contact details needed to see it.
              {coverage && <> Measured so far: {coverage}.</>}
            </>
          )}
        </p>
      </form>

      {/* ── Answer ──────────────────────────────────────────────── */}
      <div ref={resultRef} tabIndex={-1} role="region" aria-label="Roof price result" className="scroll-mt-24 focus:outline-none">
        {view.type === "house" && (
          <RoofResult key={view.house.address} house={view.house} meta={meta} page={page} startedAt={startedAt} onReset={reset} />
        )}

        {view.type === "choose" && (
          <Panel
            title={
              view.reason === "postal"
                ? `We did not find this address with postal code ${view.postal}`
                : view.reason === "places"
                  ? "This address is in two places. Which one is yours?"
                  : "Which address is yours?"
            }
          >
            {view.reason === "postal" && (
              <p className="text-sm text-slate-700 mb-3">
                {view.options.length === 1 ? "This is the house we have at that number. Is it yours?" : "These are the houses we have at that number. Is one of them yours?"}
              </p>
            )}
            {view.reason === "places" && <p className="text-sm text-slate-700 mb-3">Check the postal code to pick the right one.</p>}
            <ul className="grid gap-2">
              {view.options.map((o) => (
                <li key={o.label}>
                  <button type="button" onClick={() => pick(o)} className={`${outlineButton} w-full justify-start text-left cursor-pointer`}>
                    <MapPin className="w-4 h-4 shrink-0" aria-hidden />
                    {keepPostal(o.label)}
                  </button>
                </li>
              ))}
            </ul>
            <p className="text-sm text-slate-600 mt-4">
              None of these?{" "}
              <a href={quoteHref} onClick={toQuoteForm} className="font-semibold text-trust-700 underline underline-offset-4">
                Ask for a free quote instead
              </a>
              .
            </p>
          </Panel>
        )}

        {view.type === "number_missing" && (
          <Panel title={`We have not measured number ${view.number} on ${view.street.display} yet`}>
            <p className="text-slate-700 leading-relaxed mb-4">
              We hold roof measurements for other houses on this street, but not this one. Please check the number
              {view.nearby.length > 0 ? ", or pick yours below" : ""}. You can still get a free quote: a roofer measures the roof on a visit.
            </p>
            {view.nearby.length > 0 && (
              <ul className="flex flex-wrap gap-2 mb-5" aria-label={`Measured houses on ${view.street.display}`}>
                {view.nearby.map((h) => (
                  <li key={h.number}>
                    <button
                      type="button"
                      onClick={() => showHouse(h)}
                      className="px-3.5 py-2 rounded-lg border-2 border-trust-700 text-trust-700 font-semibold hover:bg-trust-700 hover:text-white transition-colors cursor-pointer"
                    >
                      {h.number}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {quoteLink}
          </Panel>
        )}

        {view.type === "not_covered" && (
          <Panel title="We have not measured this street yet">
            <p className="text-slate-700 leading-relaxed mb-5">
              {coverage ? <>Our roof survey covers {coverage} so far. </> : null}
              You can still get a free quote: tell us about the job and a local roofer measures your roof on a visit.
            </p>
            {quoteLink}
          </Panel>
        )}

        {view.type === "error" && (
          <Panel title="We could not check that address just now">
            <p className="text-slate-700 leading-relaxed mb-5">
              The roof lookup did not answer. Please try again in a moment, or ask for a free quote and we will measure your roof on a visit.
            </p>
            {quoteLink}
          </Panel>
        )}
      </div>
    </div>
  );
}

/** Keeps the postal code at the end of an address on one line. */
function keepPostal(address: string): string {
  return address.replace(/([A-Z]\d[A-Z]) (\d[A-Z]\d)$/, "$1\u00a0$2");
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mt-6 pt-6 border-t border-slate-200">
      <h3 className="text-lg font-bold text-slate-900 mb-2 text-balance">{title}</h3>
      {children}
    </div>
  );
}

/* ── The measured roof and its price ────────────────────────────────── */

function Fact({ label, value, unit, sub }: { label: string; value: string; unit?: string; sub: string }) {
  return (
    <div className="rounded-xl bg-trust-50 border border-trust-100 px-3 py-3 min-w-0">
      <dt className="text-xs font-semibold text-slate-600">{label}</dt>
      <dd className="mt-0.5">
        <span className="font-heading text-xl sm:text-2xl font-bold text-slate-900 tabular-nums">{value}</span>
        {unit && <span className="text-sm text-slate-700 whitespace-nowrap"> {unit}</span>}
        <span className="block text-xs text-slate-600 mt-0.5">{sub}</span>
      </dd>
    </div>
  );
}

function RoofResult({
  house,
  meta,
  page,
  startedAt,
  onReset,
}: {
  house: House;
  meta: RoofMeta | null;
  page: string;
  startedAt: number;
  onReset: () => void;
}) {
  const { roof } = house;
  const approxAddress = addressIsApproximate(meta, house.street.city);
  const reason = noPriceReason(roof);
  const prices = useMemo(() => priceAllMaterials(roof, PRICING, { firmEnabled: FIRM_PRICE_ENABLED }), [roof]);
  const split = splitRoof(roof);
  const [materialId, setMaterialId] = useState(reason ? "unsure" : split.kind === "flat" ? FLAT_MATERIAL_ID : PRICING.materials[0].id);
  const [booking, setBooking] = useState(false);
  const groupName = useId();
  const secondUid = useId();

  // A second material on part of the sloped roof: the person's own figure, never measured.
  // Starts on the last material in the list that is not the main one (steel, with today's list).
  const [secondOn, setSecondOn] = useState(false);
  const [secondId, setSecondId] = useState(() => PRICING.materials.filter((m) => m.id !== PRICING.materials[0].id).at(-1)?.id ?? "");
  const [secondText, setSecondText] = useState("");
  const maxSecond = reason || split.kind === "flat" || PRICING.materials.length < 2 ? 0 : maxSecondSqFt(roof);

  // Picking the second material as the main one swaps the two, so they are never the same
  function chooseMaterial(id: string) {
    if (id === secondId) setSecondId(materialId);
    setMaterialId(id);
  }

  const chosen = prices.find((p) => p.material.id === materialId)?.price;
  const opts = { firmEnabled: FIRM_PRICE_ENABLED };
  const asked: SecondMaterialInput | null =
    secondOn && maxSecond >= 1 && secondText.trim() !== "" ? { materialId: secondId, sqFt: parseSqFt(secondText) } : null;
  const priced = !reason && chosen && chosen.kind !== "none" ? priceBreakdown(roof, materialId, PRICING, opts, asked) : null;
  const secondError = priced?.kind === "invalid_second" ? secondMaterialErrorWords(priced.error, roof) : "";
  // An entry that is refused changes nothing: the estimate stays the one without a second material
  const plain = priced?.kind === "invalid_second" ? priceBreakdown(roof, materialId, PRICING, opts) : priced;
  const quote: PriceBreakdown | null = plain?.kind === "priced" ? plain : null;
  const price: PricedRoof | null = quote ? quote.price : null;
  const second: SecondMaterialInput | null = price?.second ? { materialId: price.second.materialId, sqFt: price.second.sqFt } : null;

  const sqFt = formatSquaresAsSqFt(roof.squares);
  const wholeNumber = (n: number) => n.toLocaleString("en-CA");
  // A part-flat roof can read under 2/12 on its sloped part; "Flat" would be the wrong word for it
  const pitchWord = split.kind === "flat" ? "Flat" : split.kind === "part_flat" && roof.pitch12 < FLAT_PITCH12 ? "Low" : formatPitch(roof.pitch12);
  const flatNote = price ? flatSentence(price) : "";
  const flatNoteCut = flatNote.indexOf(". ") + 1;
  const couldChange = PRICING.could_change.map(perSquareWordsToSqFt);
  const main = couldChange.slice(0, 5);
  const more = couldChange.slice(5);

  return (
    <div className="mt-6 pt-6 border-t border-slate-200">
      <div className="flex items-start justify-between gap-3 mb-4">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-trust-700 mb-0.5">{roof.conf >= 1 ? "Your roof, as measured" : "Your address"}</p>
          <h3 className="text-lg sm:text-xl font-bold text-slate-900 text-balance">{keepPostal(house.address)}</h3>
        </div>
        <button type="button" onClick={onReset} className="shrink-0 text-sm font-semibold text-trust-700 underline underline-offset-4 py-1 cursor-pointer">
          Change
        </button>
      </div>

      <RoofPhoto house={house} />

      {/* Measurements — hidden when the survey could not see the roof well enough to trust them */}
      {roof.conf >= 1 && (
        <dl className="grid grid-cols-3 gap-2 sm:gap-3 mb-4">
          <Fact
            label={split.kind === "part_flat" ? "Whole roof" : "Roof size"}
            value={sqFt.replace(" sq ft", "")}
            unit="sq ft"
            sub={`${formatSquares(roof.squares)} squares${split.kind === "part_flat" ? ", sloped and flat" : split.kind === "flat" ? " of flat roof" : " of roof"}`}
          />
          <Fact
            label={split.kind === "part_flat" ? "Pitch, sloped part" : "Pitch"}
            value={pitchWord}
            sub={split.kind === "flat" ? "flat or nearly flat" : describePitch(roof.pitch12)}
          />
          <Fact label="Building" value={formatStoreys(roof.storeys).split(" ")[0]} unit={formatStoreys(roof.storeys).split(" ")[1]} sub={`${roof.facets} roof faces`} />
          {split.kind === "part_flat" && (
            <div className="col-span-3 grid grid-cols-2 gap-2 sm:gap-3">
              <Fact label="Sloped part" value={formatSquaresAsSqFt(split.pitched).replace(" sq ft", "")} unit="sq ft" sub="priced in the material you pick" />
              <Fact label="Flat part" value={formatSquaresAsSqFt(split.flat).replace(" sq ft", "")} unit="sq ft" sub="priced as flat membrane" />
            </div>
          )}
          <p className="col-span-3 text-xs text-slate-600">Areas are in square feet. 1 roofing square = 100 sq ft.</p>
        </dl>
      )}

      <p className="flex items-start gap-2 text-sm text-slate-700 leading-relaxed mb-6">
        <Info className="w-4 h-4 text-trust-700 shrink-0 mt-0.5" aria-hidden />
        <span>
          {roof.conf >= 1 ? "Measured" : "We looked at this roof"} {describeSurvey(meta?.flights, meta?.houses_by_survey_year)}, using laser height data. Nobody has been on your roof.{" "}
          <strong className="font-semibold text-slate-900">
            {surveyAgeNote(meta?.flights, meta?.houses_by_survey_year)}
          </strong>
        </span>
      </p>

      {approxAddress && roof.conf >= 1 && (
        <p className="flex items-start gap-2 text-sm text-slate-700 leading-relaxed mb-6 -mt-3">
          <Info className="w-4 h-4 text-trust-700 shrink-0 mt-0.5" aria-hidden />
          <span>
            Public address records for {house.street.city} mark houses along the street, not on each building, so this could be the roof
            next door. We only show an estimate where the roofs on either side are the same size, and the roofer confirms which roof is yours.
          </span>
        </p>
      )}

      {price ? (
        <>
          {/* Said plainly, before any number: part of this roof is flat and that widens the range */}
          {flatNote && (
            <p role="note" className="rounded-xl border border-trust-200 bg-trust-50 px-4 py-3 text-sm text-slate-800 leading-relaxed mb-5">
              <strong className="font-semibold text-slate-900">{flatNote.slice(0, flatNoteCut)}</strong>
              {flatNote.slice(flatNoteCut)}
            </p>
          )}

          {/* Material — only the sloped part has a choice; a roof that is all flat has none */}
          {price.roofKind !== "flat" && (
          <fieldset className="mb-5">
            <legend className="text-sm font-semibold text-slate-800 mb-2">
              {price.roofKind === "part_flat" ? "Roofing material for the sloped part" : "Roofing material"}
            </legend>
            <div className="grid gap-2">
              {prices.map(({ material, price: p }) => {
                if (p.kind === "none") return null;
                const { name, note } = splitLabel(material.label);
                const on = material.id === materialId;
                return (
                  <label
                    key={material.id}
                    className={`flex items-center gap-3 rounded-xl border-2 px-3.5 py-3 cursor-pointer transition-colors has-[:focus-visible]:outline has-[:focus-visible]:outline-[3px] has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-trust-600 ${
                      on ? "border-trust-700 bg-trust-50" : "border-slate-200 bg-white hover:border-slate-400"
                    }`}
                  >
                    <input
                      type="radio"
                      name={groupName}
                      value={material.id}
                      checked={on}
                      onChange={() => chooseMaterial(material.id)}
                      className="w-5 h-5 shrink-0 accent-trust-700 focus:outline-none"
                    />
                    <span className="min-w-0 flex-1 sm:flex sm:items-center sm:justify-between sm:gap-4">
                      <span className="block min-w-0">
                        <span className="block font-semibold text-slate-900 leading-snug">{name}</span>
                        {note && <span className="block text-xs text-slate-600 leading-snug">{note}</span>}
                      </span>
                      <span className="block text-sm font-semibold text-slate-800 tabular-nums whitespace-nowrap mt-0.5 sm:mt-0">{formatPrice(p)}</span>
                    </span>
                  </label>
                );
              })}
            </div>
          </fieldset>
          )}

          {/* A second material on part of the sloped roof — typed by the person, since the survey cannot see materials */}
          {maxSecond >= 1 && (
            <div className="mb-5 -mt-1">
              <label className="flex items-start gap-3 text-sm font-semibold text-slate-800 cursor-pointer">
                <input
                  type="checkbox"
                  checked={secondOn}
                  onChange={(e) => setSecondOn(e.target.checked)}
                  className="mt-0.5 w-5 h-5 shrink-0 rounded border-slate-400 accent-trust-700"
                />
                Part of the sloped roof in a different material?
              </label>
              {secondOn && (
                <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3.5">
                  <p className="text-sm text-slate-700 leading-relaxed mb-3">
                    The laser survey measures the shape of a roof, not what it is made of, so the second material and its area are your own figures.
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label htmlFor={`${secondUid}-material`} className="block text-sm font-medium text-slate-700 mb-1.5">Second material</label>
                      <select
                        id={`${secondUid}-material`}
                        value={secondId}
                        onChange={(e) => setSecondId(e.target.value)}
                        className="w-full px-3.5 py-3 rounded-lg border border-slate-400 bg-white text-slate-900 text-base focus:outline-none focus:ring-2 focus:ring-trust-600 focus:border-transparent"
                      >
                        {PRICING.materials.filter((m) => m.id !== materialId).map((m) => (
                          <option key={m.id} value={m.id}>{splitLabel(m.label).name}</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor={`${secondUid}-area`} className="block text-sm font-medium text-slate-700 mb-1.5">Its area, in sq ft</label>
                      <input
                        id={`${secondUid}-area`}
                        type="text"
                        inputMode="numeric"
                        autoComplete="off"
                        maxLength={12}
                        placeholder="For example 300"
                        value={secondText}
                        onChange={(e) => setSecondText(e.target.value)}
                        aria-invalid={secondError ? true : undefined}
                        aria-describedby={`${secondUid}-hint`}
                        className={`w-full px-3.5 py-3 rounded-lg border bg-white text-slate-900 text-base tabular-nums placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-trust-600 focus:border-transparent ${
                          secondError ? "border-red-600" : "border-slate-400"
                        }`}
                      />
                    </div>
                  </div>
                  <p id={`${secondUid}-hint`} className="text-xs text-slate-600 leading-relaxed mt-2">
                    A whole number from 1 to {wholeNumber(maxSecond)} sq ft. The sloped {split.kind === "part_flat" ? "part" : "roof"} measures{" "}
                    {formatSquaresAsSqFt(split.pitched)}, and the main material keeps at least {MIN_MAIN_SQFT} sq ft of it.
                  </p>
                  {secondError && (
                    <p role="alert" className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg px-3 py-2 mt-2 leading-relaxed">
                      {secondError} The estimate below has no second material in it.
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Price */}
          <div className="rounded-xl border-2 border-trust-700 bg-white p-4 sm:p-5 mb-4">
            <p className="text-sm font-semibold text-trust-700">
              {price.kind === "firm"
                ? "Firm price"
                : price.roofKind === "flat"
                  ? "Flat roof estimate — wider range"
                  : price.conf === 2 && price.roofKind === "pitched"
                    ? "Estimate"
                    : "Estimate — wider range"}
              <span className="text-slate-600 font-normal"> · before HST</span>
            </p>
            <p className="font-heading font-bold text-slate-900 text-[1.7rem] sm:text-4xl leading-tight tabular-nums whitespace-nowrap mt-1">
              {formatPrice(price)}
            </p>
            <p className="text-sm text-slate-700 tabular-nums mt-1">
              {formatPrice(price, true)} with {Math.round(price.hstRate * 100)}% HST
            </p>
            {/* The estimate part by part: each line is its share of the total, and the lines add up to it */}
            {quote && quote.lines.length > 1 && (
              <div className="mt-3 pt-3 border-t border-slate-200">
                <table className="w-full text-sm">
                  <caption className="text-left font-semibold text-slate-900 mb-1">
                    Estimate by part <span className="font-normal text-slate-600">· before HST</span>
                  </caption>
                  <tbody>
                    {quote.lines.map((line) => (
                      <tr key={line.part} className="border-b border-slate-200 align-top">
                        <th scope="row" className="text-left font-normal py-2 pr-3">
                          <span className="block font-semibold text-slate-900 leading-snug">{line.label}</span>
                          <span className="block text-slate-700 leading-snug">
                            {line.materialName} · <span className="tabular-nums whitespace-nowrap">{wholeNumber(line.sqFt)} sq ft</span>
                          </span>
                        </th>
                        <td className="py-2 text-right font-semibold text-slate-900 tabular-nums whitespace-nowrap">{formatLineRange(line)}</td>
                      </tr>
                    ))}
                    <tr className="align-top">
                      <th scope="row" className="text-left font-normal pt-2 pr-3">
                        <span className="block font-bold text-slate-900 leading-snug">Total</span>
                        <span className="block text-slate-700 leading-snug tabular-nums">{wholeNumber(quote.totalSqFt)} sq ft</span>
                      </th>
                      <td className="pt-2 text-right font-bold text-slate-900 tabular-nums whitespace-nowrap">{formatPrice(price)}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
            <p className="text-sm text-slate-700 leading-relaxed mt-3 pt-3 border-t border-slate-200">
              {price.kind === "firm"
                ? "This is a firm price for the work listed under “What the price includes”. Only the items listed below can change it, and only if you agree in writing first."
                : price.roofKind !== "pitched"
                  ? `This is an estimate, not a firm price. ${price.roofKind === "flat" ? "A flat roof" : "The flat part"} is priced by the membrane, the drainage and what is under the surface, and none of that can be seen from the air, so the range is ${Math.round(price.rangePct * 100)}% either side of ${formatCad(price.mid)}. A roofer confirms the size, the membrane and the final price with you before any work is booked.`
                : price.conf === 2
                  ? "This is an estimate, not a firm price. Two separate survey flights agree on the size of this roof. A roofer confirms the final price with you before any work is booked."
                  : "This is an estimate, not a firm price. The range is wider because this roof was harder to measure from the air — for example trees over the roof, a roof joined to a neighbour, or only one clear survey flight. A roofer confirms the size and the final price with you before any work is booked."}
              {price.second && " The area in the second material is the figure you typed, not a measurement, and the roofer checks it on the roof."}
              {price.minJobApplied && ` Small roofs are priced at the minimum job of ${formatCad(PRICING.min_job)}.`}
            </p>
            {(price.roofKind !== "pitched" || price.second) && (
              <div className="text-sm text-slate-700 leading-relaxed mt-3 pt-3 border-t border-slate-200">
                <p className="font-semibold text-slate-900 mb-1">How it adds up</p>
                <ul className="space-y-1">
                  {explainPrice(price, PRICING).map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          {/* Book */}
          {booking ? (
            <RoofBookingForm
              mode="booking"
              house={house}
              price={price}
              materialId={materialId}
              onMaterialChange={chooseMaterial}
              second={second}
              page={page}
              startedAt={startedAt}
              onCancel={() => setBooking(false)}
            />
          ) : (
            <div>
              <button type="button" onClick={() => setBooking(true)} className={`${ctaButton} w-full cursor-pointer`}>
                Book this roof
                <ArrowRight className="w-5 h-5" aria-hidden />
              </button>
              <p className="text-center text-xs text-slate-600 mt-2">No payment online. We confirm the price and date with you first.</p>
            </div>
          )}

          {/* What could change it */}
          <div className="mt-6">
            <h4 className="font-semibold text-slate-900 mb-2">What could change this price</h4>
            <ul className="list-disc pl-5 space-y-1.5 text-sm text-slate-700 leading-relaxed">
              {main.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
            {more.length > 0 && (
              <details className="mt-2 text-sm">
                <summary className="cursor-pointer font-semibold text-trust-700 py-1.5">Show {more.length} more</summary>
                <ul className="list-disc pl-5 space-y-1.5 text-slate-700 leading-relaxed mt-1">
                  {more.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </details>
            )}
            <details className="mt-1 text-sm">
              <summary className="cursor-pointer font-semibold text-trust-700 py-1.5">What the price includes</summary>
              {price.roofKind !== "flat" && (
                <ul className="list-disc pl-5 space-y-1.5 text-slate-700 leading-relaxed mt-1">
                  {PRICING.includes.map(perSquareWordsToSqFt).map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              )}
              {price.roofKind !== "pitched" && (
                <p className="text-slate-700 leading-relaxed mt-2">
                  {price.roofKind === "part_flat" ? "The list above is for the sloped part. The flat part is" : "A flat roof is"} priced per square foot, installed, for a new
                  membrane (two-ply modified bitumen, EPDM or TPO), from published Ontario price guides. A roofer confirms the membrane and
                  what is included before any work is booked. HST is not included.
                </p>
              )}
            </details>
          </div>
        </>
      ) : (
        <>
          {/* No online price: low confidence, a flat reading with no measured flat part, or a size we do not price online */}
          <div className="rounded-xl border-2 border-trust-700 bg-white p-4 sm:p-5 mb-4">
            <p className="text-sm font-semibold text-trust-700">No online price for this roof</p>
            <p className="font-heading font-bold text-slate-900 text-xl leading-snug mt-1">This one needs a free visit</p>
            <p className="text-sm text-slate-700 leading-relaxed mt-2">
              {reason === "low_confidence" && approxAddress
                ? `Either the survey could not see this roof clearly, or public address records for ${house.street.city} do not say exactly which roof on the street is yours and the roofs next door differ in size. We would rather not show a number than show your neighbour's.`
                : reason === "low_confidence"
                ? "The survey could not see this roof clearly enough for us to trust the measurement — usually heavy tree cover, a roof joined to a neighbour, or work done since the flights. We would rather not show a number than show a wrong one."
                : reason === "flat_roof"
                  ? "This roof reads as flat, and our file for it does not say how much of it is. Flat roofs are priced by the membrane, the drainage and what is under the surface, and none of that can be seen from the air."
                  : "The measured size is outside what we price online for a house, so a roofer should look at it in person."}{" "}
              A roofer measures it on site and gives you a written quote, at no cost.
            </p>
          </div>

          {booking ? (
            <RoofBookingForm
              mode="visit"
              house={house}
              price={null}
              materialId={materialId}
              onMaterialChange={setMaterialId}
              page={page}
              startedAt={startedAt}
              onCancel={() => setBooking(false)}
            />
          ) : (
            <div>
              <button type="button" onClick={() => setBooking(true)} className={`${ctaButton} w-full cursor-pointer`}>
                Book a free roof visit
                <ArrowRight className="w-5 h-5" aria-hidden />
              </button>
              <p className="text-center text-xs text-slate-600 mt-2">No cost and no obligation.</p>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** The city's air photo of the house with the map outline drawn on it. Toronto only: the photo is the City of Toronto's. */
function RoofPhoto({ house }: { house: House }) {
  const photo = useMemo(() => airPhoto(house), [house]);
  const [failed, setFailed] = useState(false);
  if (!photo || failed) return null;
  const o = house.roof.outline ?? [];
  const pts: string[] = [];
  for (let i = 0; i + 1 < o.length; i += 2) pts.push(`${o[i] / 10},${-o[i + 1] / 10}`);
  const h = photo.half;
  return (
    <figure className="mb-5">
      <div className="relative aspect-square w-full max-w-md overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
        {/* eslint-disable-next-line @next/next/no-img-element -- served by the City of Toronto, one picture per address */}
        <img
          src={photo.src}
          alt={`Air photo of ${house.address}, seen from above`}
          width={640}
          height={640}
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
          className="absolute inset-0 h-full w-full object-cover"
        />
        {pts.length >= 3 && (
          <svg viewBox={`${-h} ${-h} ${2 * h} ${2 * h}`} className="absolute inset-0 h-full w-full" aria-hidden="true">
            <polygon points={pts.join(" ")} fill="none" stroke="#0f172a" strokeWidth={h / 45} strokeLinejoin="round" opacity={0.55} />
            <polygon points={pts.join(" ")} fill="none" stroke="#ffffff" strokeWidth={h / 90} strokeLinejoin="round" />
          </svg>
        )}
      </div>
      <figcaption className="mt-2 text-xs text-slate-500 max-w-md">
        City of Toronto air photo, {photo.year}, north up. The white line is this building on the open map. Check it is your house: if the
        line is on a different roof, tell the roofer before you rely on the number.
      </figcaption>
    </figure>
  );
}
