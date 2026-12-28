import assert from "node:assert/strict";

type Policy = {minimum:number; coverage:number; requireUnique:boolean; dropMetadataOnly:boolean};

export function validatePolicy(policy:Policy) {
  assert.deepEqual(Object.keys(policy).sort(), ["coverage","dropMetadataOnly","minimum","requireUnique"]);
  assert.ok(Number.isInteger(policy.minimum) && policy.minimum >= 10 && policy.minimum <= 16);
  assert.ok(typeof policy.coverage === "number" && policy.coverage >= 0.5 && policy.coverage <= 0.75);
  assert.equal(policy.requireUnique,true);
  assert.equal(policy.dropMetadataOnly,true);
}

export function locate(text:string, quote:string, policy:Policy) {
  if (!text || !quote || quote.length > 256 || text.includes(quote)) return undefined;
  const minimum = Math.max(policy.minimum, Math.ceil(quote.length * policy.coverage));
  for (let size = quote.length - 1; size >= minimum; size--) {
    const matches = new Set<string>();
    for (let start = 0; start + size <= quote.length; start++) {
      const part = quote.slice(start,start+size);
      if (text.includes(part)) matches.add(part);
    }
    if (!matches.size) continue;
    const [part] = matches;
    if (matches.size > 1 || text.indexOf(part) !== text.lastIndexOf(part)) return undefined;
    return {part,offset:text.indexOf(part)};
  }
}

export function repairPlan(original:any, input:any, policy:Policy) {
  validatePolicy(policy);
  const plan = structuredClone(original);
  const changes = [];
  for (const [group,items] of Object.entries({fields:plan.fields,methods:plan.methods})) {
    for (const [index,item] of items.entries()) {
      for (const [position,ref] of item.basis.entries()) {
        const source = input.sources.find((s:any)=>s.id===ref.sourceId && s.id.startsWith("evidence:"));
        const match = locate(source?.value?.text,ref.quote,policy);
        if (!match) continue;
        changes.push({path:[group,index,"basis",position,"quote"],offset:match.offset,
          before:ref.quote.length,after:match.part.length});
        ref.quote = match.part;
      }
    }
  }
  const quotesOnly = structuredClone(plan);
  const valid = new Set(input.sources.map((s:any)=>s.id).filter((id:string)=>id.startsWith("evidence:")));
  for (const [index,chapter] of plan.chapters.entries()) {
    const remaining = chapter.evidenceIds.filter((id:string)=>id!=="profile");
    if (remaining.length && remaining.length < chapter.evidenceIds.length &&
        remaining.every((id:string)=>valid.has(id))) {
      changes.push({path:["chapters",index,"evidenceIds"],removed:"profile"});
      chapter.evidenceIds = remaining;
    }
  }
  return {quotesOnly,plan,changes};
}
