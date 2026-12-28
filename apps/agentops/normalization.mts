// Fail closed on ambiguous choices. Keep the original value for the business validator.
export function normalizeMethod(value:string, allowed:string[], rule:string) {
  if (rule !== "unique_allowed_intersection") throw Error("Unsupported rule");
  const parts = value.split("、").map(part=>part.trim());
  const matches = [...new Set(allowed.filter(item=>item && parts.includes(item)))];
  return matches.length === 1 ? matches[0] : value;
}
