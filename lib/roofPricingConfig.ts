import pricingJson from "./roofPricing.json";
import type { PricingConfig } from "./roofPricing";

/**
 * The pricing numbers in force. To change a price, edit lib/roofPricing.json
 * (shape: PricingConfig in lib/roofPricing.ts) and run `npm test`.
 */
export const PRICING = pricingJson as PricingConfig;
