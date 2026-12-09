export function parsePageSelection(input: string, count: number): number[] {
  const values = new Set<number>();
  for (const part of input.split(",").map(value => value.trim()).filter(Boolean)) {
    const match = /^(\d+)(?:\s*-\s*(\d+))?$/.exec(part);
    if (!match) throw new Error("Seiten als Zahlen oder Bereiche eingeben, z. B. 1, 3-5.");
    const first = Number(match[1]); const last = Number(match[2] ?? match[1]);
    if (!Number.isSafeInteger(first) || !Number.isSafeInteger(last) || first < 1 || last > count || last < first || last-first >= 30) throw new Error("Seitenbereich außerhalb der Auswahl oder zu groß.");
    for (let page=first; page<=last; page++) {values.add(page); if (values.size > 30) throw new Error("Maximal 30 Seiten pro Auftrag.");}
  }
  return [...values].sort((a,b)=>a-b);
}
