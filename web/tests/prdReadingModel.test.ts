import { prdAudienceSections, prdChanges, prdSections } from "../src/components/prd/prdReadingModel.js";

function assert(value: unknown, message: string) {
  if (!value) throw new Error(message);
}

const md = ["# Store", "Intro", "## Price", "7.00", "## Cart", "Zero removes item", "~~~", "## Code", "~~~", "### Speed", "5 seconds", "## Cart", "More"].join("\n");
const sections = prdSections(md, "Store");
assert(sections.map(s => s.content).join("") === md, "sections must preserve the exact body");
assert(sections.map(s => s.id).join(",") === "0,1,2,3", "title, duplicate sections and nested headings");
assert(sections[3].line === 12, "line offsets include fenced lines");
const audience = prdAudienceSections(sections, sections[0].content + sections[3].content, "Store");
assert(audience.map(s => s.id).join(",") === "0,3", "filtered views retain the original section number");
const changes = prdChanges([
  "--- v1", "+++ v2", "@@ -2,5 +2,5 @@", " Intro", " ## Price", "-6.00", "+7.00",
  " ## Cart", "-Zero resets", "+Zero removes item", "@@ -11 +11 @@", "-4 seconds", "+5 seconds",
  "@@ -14 +13,0 @@", "-Old rule",
].join("\n"), sections);
assert(changes.size === 3, "diff header is not treated as a change");
assert(changes.get(1)?.[0].removed[0] === "6.00", "old line");
assert(changes.get(2)?.[1].added[0] === "5 seconds", "different hunks in a single section");
assert(changes.get(3)?.[0].removed[0] === "Old rule", "a removed trailing line remains visible");
const long = "## long\n" + "long line\n".repeat(8000) + "## next\nmore";
const pages = prdSections(long, "test");
assert(pages.some(s => s.plain) && pages[pages.length - 1].page > 0, "oversized sections use plain fallback pages");
assert(pages.map(s => s.content).join("") === long, "paging never loses data");
console.log("prdReadingModel.test.ts OK");
