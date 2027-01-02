import { Resend } from "resend";
import { NextRequest, NextResponse } from "next/server";
import { escapeHtml, isRateLimited, looksLikeBot, validateFields } from "@/lib/formGuard";
import { appendRow, sheetTimestamp } from "@/lib/sheets";
import { CAN_EMAIL_CUSTOMERS, FROM_ADDRESS } from "@/lib/email";
import { FIRM_PRICE_ENABLED, LEAD_INBOX, PHONE_DISPLAY, PHONE_TEL } from "@/lib/site";
import { PRICING } from "@/lib/roofPricingConfig";
import {
  FLAT_MATERIAL_ID, explainPrice, formatPitch, formatPrice, formatSquares, formatSquaresAsSqFt, formatStoreys, priceBreakdown, splitLabel, splitRoof,
  type PricedRoof, type RoofInput, type SecondMaterialInput,
} from "@/lib/roofPricing";

/**
 * Booking request from the instant roof price box (components/RoofBookingForm.tsx).
 *
 * Same lead path as /api/submit-lead — spam guards, one email to the lead
 * inbox, one row in the "Leads" sheet — but it also carries the measured roof
 * and the price the homeowner was shown, so the owner can confirm that price
 * and a date with a roofer. Nothing is charged and no contract is made here.
 */

const resend = new Resend(process.env.RESEND_API_KEY);

const CONF_WORDS = ["0 — low: not priced online", "1 — medium: wider range", "2 — high: two survey flights agree"];

interface BookingBody {
  kind?: unknown;
  name?: unknown;
  phone?: unknown;
  email?: unknown;
  preferredWeek?: unknown;
  material?: unknown;
  /** Part of the sloped roof in a second material, typed by the homeowner: { materialId, sqFt } */
  second?: unknown;
  consent?: unknown;
  address?: unknown;
  city?: unknown;
  page?: unknown;
  roof?: unknown;
  priceShown?: unknown;
}

/** Roof facts as sent by the browser, kept only when every number is sane. */
function readRoof(value: unknown): RoofInput | null {
  if (!value || typeof value !== "object") return null;
  const r = value as Record<string, unknown>;
  const num = (v: unknown, min: number, max: number) => (typeof v === "number" && Number.isFinite(v) && v >= min && v <= max ? v : null);
  const squares = num(r.squares, 0, 2000);
  const pitch12 = num(r.pitch12, 0, 60);
  const facets = num(r.facets, 0, 500);
  const storeys = num(r.storeys, 0, 10);
  const conf = num(r.conf, 0, 2);
  if (squares === null || pitch12 === null || facets === null || storeys === null || conf === null) return null;
  // The flat part is optional (older pages do not send it) and can never be more than the roof
  const flatSquares = Math.min(num(r.flatSquares, 0, 2000) ?? 0, squares);
  return { squares, pitch12, facets, storeys, conf, ...(flatSquares > 0 ? { flatSquares } : {}) };
}

/** The second material as sent by the browser; whether it fits this roof is checked by priceBreakdown. */
function readSecond(value: unknown): SecondMaterialInput | null {
  if (!value || typeof value !== "object") return null;
  const s = value as Record<string, unknown>;
  if (typeof s.materialId !== "string" || s.materialId.length > 40 || typeof s.sqFt !== "number" || !Number.isInteger(s.sqFt)) return null;
  return { materialId: s.materialId, sqFt: s.sqFt };
}

function row(label: string, value: string, last = false): string {
  const border = last ? "" : "border-bottom:1px solid #F1F5F9;";
  return `
                <tr>
                  <td style="padding:10px 0;${border}width:38%;vertical-align:top;">
                    <span style="font-size:12px;font-weight:600;color:#94A3B8;text-transform:uppercase;letter-spacing:0.4px;">${label}</span>
                  </td>
                  <td style="padding:10px 0;${border}">
                    <span style="font-size:15px;color:#0F172A;font-weight:500;">${value}</span>
                  </td>
                </tr>`;
}

function shell(title: string, banner: string, body: string, footer: string): string {
  return `
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${title}</title>
</head>
<body style="margin:0;padding:0;background:#F8FAFC;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#F8FAFC;padding:40px 16px;">
    <tr>
      <td align="center">
        <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">
          <tr>
            <td style="background:#0F172A;border-radius:12px 12px 0 0;padding:28px 32px;">
              <img src="https://www.localroofer.ca/brand/logo-white.png" width="160" height="40" alt="localroofer" style="display:block;border:0;" />
            </td>
          </tr>
          ${banner}
          <tr>
            <td style="background:#fff;border-radius:0 0 12px 12px;padding:32px;">
              ${body}
            </td>
          </tr>
          <tr>
            <td style="padding:20px 0 0;text-align:center;">
              <p style="margin:0;font-size:12px;color:#94A3B8;">${footer}</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>`.trim();
}

export async function POST(req: NextRequest) {
  let record: Record<string, string> | null = null;

  try {
    const body = (await req.json()) as BookingBody & { website?: unknown; elapsedMs?: unknown };

    // Bots get a fake success so they don't retry with a smarter payload
    if (looksLikeBot(body)) {
      return NextResponse.json({ success: true });
    }

    if (isRateLimited(req, "booking")) {
      return NextResponse.json({ error: "Too many requests. Please try again in a few minutes." }, { status: 429 });
    }

    const kind = body.kind === "visit" ? "visit" : "booking";
    const fields: Record<string, unknown> = {
      name: body.name,
      phone: body.phone,
      email: body.email,
      preferredWeek: body.preferredWeek,
      material: body.material,
      address: body.address,
      city: body.city ?? "",
      page: body.page ?? "",
    };

    if (!fields.name || !fields.phone || !fields.email || !fields.preferredWeek || !fields.address) {
      return NextResponse.json({ error: "Please fill in your name, phone, email and preferred week." }, { status: 400 });
    }
    const invalid = validateFields(fields);
    if (invalid) {
      return NextResponse.json({ error: invalid }, { status: 400 });
    }
    const { name, phone, email, preferredWeek, address, city, page } = fields as Record<string, string>;
    const digits = phone.replace(/\D/g, "").length;
    if (digits < 10 || digits > 15) {
      return NextResponse.json({ error: "Please enter a phone number with its area code." }, { status: 400 });
    }
    if (body.consent !== true) {
      return NextResponse.json({ error: "Please tick the box so we may contact you about this roof." }, { status: 400 });
    }

    // Work the price out again here from the roof facts, so the owner's record
    // follows the pricing in force rather than whatever a browser sent.
    const roof = readRoof(body.roof);
    const split = roof ? splitRoof(roof) : null;
    // A roof that is all flat has no material to choose: it is priced, and recorded, as flat membrane
    const flatOnly = split?.kind === "flat" && Boolean(PRICING.flat);
    const material = PRICING.materials.find((m) => m.id === fields.material);
    const mainId = material?.id ?? FLAT_MATERIAL_ID;
    const opts = { firmEnabled: FIRM_PRICE_ENABLED };
    // A second material that does not fit this roof is left out; the "Check" row then shows the two prices differ
    const asked = kind === "booking" ? readSecond(body.second) : null;
    const withSecond = roof && (material || flatOnly) && asked ? priceBreakdown(roof, mainId, PRICING, opts, asked) : null;
    const priced =
      withSecond?.kind === "priced" ? withSecond : roof && (material || flatOnly) ? priceBreakdown(roof, mainId, PRICING, opts) : null;
    const price: PricedRoof | null = kind === "booking" && priced?.kind === "priced" ? priced.price : null;
    const secondMaterial = price?.second ? PRICING.materials.find((m) => m.id === price.second!.materialId) : undefined;
    const secondWords =
      price?.second && secondMaterial ? `${price.second.sqFt.toLocaleString("en-CA")} sq ft of ${splitLabel(secondMaterial.label).name} (area typed by the homeowner)` : "";
    const materialLabel = (flatOnly ? PRICING.flat!.label : material?.label ?? "Not sure yet") + (secondWords ? `, plus ${secondWords}` : "");

    if (kind === "booking" && !price) {
      return NextResponse.json(
        { error: "We could not price this roof. Please ask for a free visit instead, or call us." },
        { status: 400 }
      );
    }

    const shown = body.priceShown as { low?: unknown; high?: unknown } | undefined;
    const browserDiffers =
      price && shown && typeof shown.low === "number" && typeof shown.high === "number" && (shown.low !== price.low || shown.high !== price.high);

    const priceWords = price
      ? `${formatPrice(price)} + HST (${price.kind === "firm" ? "firm price" : "estimate"}); ${formatPrice(price, true)} with HST`
      : "No price shown — free visit requested";
    const flatWords =
      split?.kind === "part_flat"
        ? ` (${formatSquaresAsSqFt(split.pitched)} sloped + ${formatSquaresAsSqFt(split.flat)} flat)`
        : split?.kind === "flat"
          ? " (all flat)"
          : "";
    const roofWords = roof
      ? `${formatSquaresAsSqFt(roof.squares)}${flatWords}, ${formatSquares(roof.squares)} squares, ${split?.kind === "flat" ? "flat roof" : `pitch ${formatPitch(roof.pitch12)}`}, ${formatStoreys(roof.storeys)}, ${roof.facets} roof faces`
      : "Not measured";
    const confWords = roof ? CONF_WORDS[roof.conf >= 2 ? 2 : roof.conf >= 1 ? 1 : 0] : "—";
    const jobWords = kind === "booking" ? "Roof replacement — booked from instant price" : "Free roof visit — asked from instant price";

    const timestamp = new Date().toLocaleString("en-CA", {
      timeZone: "America/Toronto",
      dateStyle: "full",
      timeStyle: "short",
    });

    record = { kind, name, phone, email, address, city, preferredWeek, material: materialLabel, roof: roofWords, confidence: confWords, price: priceWords, page };

    const e = escapeHtml;
    const ownerHtml = shell(
      "New roof booking",
      `<tr>
            <td style="background:${kind === "booking" ? "#C2410C" : "#1E40AF"};padding:10px 32px;">
              <p style="margin:0;font-size:13px;font-weight:700;color:#fff;text-transform:uppercase;letter-spacing:0.5px;">
                ${kind === "booking" ? "Booking request — confirm price and date" : "Free visit request — roof not priced online"}
              </p>
            </td>
          </tr>`,
      `<h2 style="margin:0 0 8px;font-size:20px;font-weight:700;color:#0F172A;">${e(address)}</h2>
              <p style="margin:0 0 24px;font-size:16px;font-weight:700;color:#C2410C;">${e(priceWords)}</p>
              <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:24px;">
                ${row("Name", e(name))}
                ${row("Phone", `<a href="tel:${e(phone)}" style="color:#C2410C;font-weight:600;text-decoration:none;">${e(phone)}</a>`)}
                ${row("Email", `<a href="mailto:${e(email)}" style="color:#C2410C;text-decoration:none;">${e(email)}</a>`)}
                ${row("Preferred week", e(preferredWeek))}
                ${row("Material", e(materialLabel))}
                ${row("Measured roof", e(roofWords))}
                ${row("Confidence", e(confWords))}
                ${price ? row("How priced", explainPrice(price, PRICING).map(e).join("<br>") + e(` Range ±${Math.round(price.rangePct * 100)}%.`)) : ""}
                ${browserDiffers ? row("Check", e(`The homeowner's screen showed $${shown!.low} – $${shown!.high}; pricing has changed since their page loaded.`)) : ""}
                ${row("From page", e(page || "—"))}
                ${row("Submitted", e(timestamp), true)}
              </table>
              <p style="margin:0 0 20px;font-size:14px;color:#334155;line-height:1.6;">
                The homeowner was told: we confirm the price and the date with a local roofer and then contact them;
                nothing is charged online and nothing is final until they agree. The roof was measured from aerial
                survey data, so changes to the house since the last flight are not in these numbers.
              </p>
              <table cellpadding="0" cellspacing="0">
                <tr>
                  <td style="border-radius:8px;background:#C2410C;">
                    <a href="tel:${e(phone)}" style="display:inline-block;padding:12px 24px;font-size:14px;font-weight:700;color:#fff;text-decoration:none;">
                      Call ${e(name.split(" ")[0])} →
                    </a>
                  </td>
                </tr>
              </table>`,
      "This notification was sent by LocalRoofer.ca · Toronto &amp; GTA"
    );

    const subject =
      kind === "booking" ? `[Roof booking] ${address} — ${price ? formatPrice(price) : ""} + HST` : `[Free visit request] ${address}`;

    // Email and Sheet are independent records — run both, and only fail the
    // request if neither one captured the booking.
    const [mailResult, sheetResult] = await Promise.allSettled([
      resend.emails
        .send({ from: FROM_ADDRESS, to: [LEAD_INBOX], replyTo: email, subject, html: ownerHtml })
        // Resend reports failures in the return value rather than throwing
        .then(({ error }) => {
          if (error) throw new Error(`Resend: ${error.message}`);
        }),
      // First ten columns match the quote-form rows; the roof and price follow
      appendRow("Leads", [
        sheetTimestamp(),
        name,
        phone,
        email,
        address,
        city,
        materialLabel,
        jobWords,
        preferredWeek,
        `${priceWords}. Roof: ${roofWords}.`,
        roof ? roof.squares.toFixed(1) : "",
        roof ? formatPitch(roof.pitch12) : "",
        roof ? String(roof.storeys) : "",
        roof ? String(roof.conf) : "",
        price ? String(price.low) : "",
        price ? String(price.high) : "",
        price ? price.kind : "",
        page,
        // Added after the columns above so older rows keep their meaning
        split && split.flat > 0 ? formatSquares(split.flat) : "",
        secondWords,
      ]),
    ]);

    if (mailResult.status === "rejected") console.error("[book-roof] email:", mailResult.reason);
    if (sheetResult.status === "rejected") console.error("[book-roof] sheet:", sheetResult.reason);

    const saved = mailResult.status === "fulfilled" || (sheetResult.status === "fulfilled" && sheetResult.value);
    if (!saved) throw new Error("Booking was not recorded by email or Sheets");

    // The booking is already safe in our inbox or sheet, so a failed confirmation is logged, not surfaced
    if (CAN_EMAIL_CUSTOMERS) {
      const { error: confirmError } = await resend.emails.send({
        from: FROM_ADDRESS,
        to: [email],
        replyTo: LEAD_INBOX,
        subject: kind === "booking" ? "We received your roof booking request" : "We received your request for a free roof visit",
        html: shell(
          "We received your request",
          "",
          `<h2 style="margin:0 0 16px;font-size:20px;font-weight:700;color:#0F172A;">Thanks, ${e(name.split(" ")[0])} — we got your request</h2>
              <table width="100%" cellpadding="0" cellspacing="0" style="background:#F8FAFC;border-radius:8px;margin-bottom:24px;">
                <tr><td style="padding:16px 20px;font-size:14px;color:#334155;line-height:1.8;">
                  <strong style="color:#0F172A;">Address:</strong> ${e(address)}<br>
                  ${price ? `<strong style="color:#0F172A;">${price.kind === "firm" ? "Price" : "Estimate"} shown:</strong> ${e(formatPrice(price))} + HST<br>` : ""}
                  <strong style="color:#0F172A;">Material:</strong> ${e(materialLabel)}<br>
                  <strong style="color:#0F172A;">Preferred week:</strong> ${e(preferredWeek)}
                </td></tr>
              </table>
              <p style="margin:0 0 16px;font-size:15px;color:#334155;line-height:1.6;">
                What happens next: we ${price ? "check this price and your preferred week" : "arrange a free visit to measure your roof"}
                with a local roofer, then call or email you to confirm. Nothing has been charged, and nothing is
                final until you agree to the price and date.
              </p>
              <p style="margin:0;font-size:15px;color:#334155;line-height:1.6;">
                Questions? Call <a href="tel:${PHONE_TEL}" style="color:#C2410C;font-weight:600;text-decoration:none;">${PHONE_DISPLAY}</a>
                or reply to this email.
              </p>`,
          "You&rsquo;re receiving this because you asked for a roof booking on LocalRoofer.ca."
        ),
      });
      if (confirmError) console.error("[book-roof] confirmation:", confirmError.message);
    }

    return NextResponse.json({ success: true });
  } catch (err) {
    console.error("[book-roof]", err);
    // Neither the inbox nor the sheet has this booking. The server log is the
    // only place left where the owner can recover it, so write it there.
    if (record) console.error("[book-roof] BOOKING NOT RECORDED — details for manual follow-up:", JSON.stringify(record));
    return NextResponse.json(
      {
        error: `We could not save your request just now, so nobody has received it. Please try again, or call ${PHONE_DISPLAY}.`,
        recorded: false,
      },
      { status: 503 }
    );
  }
}
