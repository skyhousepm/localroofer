import RoofPrice from "@/components/RoofPrice";
import { getRoofMeta } from "@/lib/roofCoverage";
import { FIRM_PRICE_ENABLED } from "@/lib/site";

/**
 * The instant roof price box in its white card. Server component: it reads the
 * roof data's meta.json when the page is built, so the coverage line is in the
 * HTML and nothing shifts when the browser takes over.
 */
export default function RoofPriceCard({
  page,
  title,
  headingLevel = "h2",
}: {
  /** For analytics: "home", "service", "city" */
  page: string;
  title?: string;
  headingLevel?: "h2" | "h3";
}) {
  const Heading = headingLevel;
  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-5 sm:p-8 shadow-[0_1px_2px_rgba(15,23,42,0.06)]">
      <Heading className="text-xl sm:text-2xl font-bold text-slate-900 mb-1 text-balance">
        {title ?? "What would a new roof cost at your address?"}
      </Heading>
      <p className="text-sm text-slate-600 leading-relaxed mb-5">
        Type your address to see your roof&apos;s measured size and {FIRM_PRICE_ENABLED ? "a price" : "a price estimate"} by material.
      </p>
      <RoofPrice meta={getRoofMeta()} page={page} />
    </div>
  );
}
