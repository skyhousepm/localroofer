/** Canonical origin — www is primary; the bare domain redirects here (next.config.mjs) */
export const SITE_URL = "https://www.localroofer.ca";

export const PHONE_DISPLAY = "(647) 876-8780";
export const PHONE_TEL = "+16478768780";

/** Public contact address shown on the site */
export const CONTACT_EMAIL = "info@localroofer.ca";

/** Private inbox that receives lead and partner notifications */
export const LEAD_INBOX = "ansik@skyhouse.ca";

/**
 * Instant roof price: may the site show ONE firm price instead of an estimate range?
 *
 * Keep this false until ALL of these are true, with the evidence on file:
 *   1. A partner crew has signed (WSIB clearance and insurance certificate seen),
 *      and has agreed in writing to do roofs at the site's price.
 *   2. Their agreed price per square is what lib/roofPricing.json holds.
 *   3. The roof measurements passed the accuracy test: sloped area within 5% of
 *      an independent measurement on at least 9 of 10 houses in the owner's held-back set.
 *
 * While false, every number is called an "estimate" and shown as a range.
 * When true, a single firm price appears only for roofs with confidence 2
 * (two survey flights agree); confidence 1 still gets a range and
 * confidence 0 or flat roofs get no price, only the offer of a free visit.
 * Calling a price "firm" when it is not is a false claim — do not flip this early.
 */
export const FIRM_PRICE_ENABLED = false;
