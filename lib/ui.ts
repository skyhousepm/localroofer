/* Shared button styles: orange only for quote and call actions, trust blue for everything else */
export const ctaButton =
  "inline-flex items-center justify-center gap-2 bg-cta hover:bg-cta-hover text-white font-semibold text-base px-6 py-3.5 rounded-lg transition-colors";
export const outlineButton =
  "inline-flex items-center justify-center gap-2 bg-white border-2 border-trust-700 text-trust-700 hover:bg-trust-700 hover:text-white font-semibold text-base px-6 py-3 rounded-lg transition-colors";

/** Fired on window by the roof price box when an address is not measured; the quote form fills in its address field from it */
export const PREFILL_ADDRESS_EVENT = "localroofer:prefill-address";
