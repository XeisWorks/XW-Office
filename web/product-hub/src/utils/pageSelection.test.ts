import { describe, expect, it } from "vitest";
import { parsePageSelection } from "./pageSelection";
describe("sample page selection",()=>{
  it("sorts and deduplicates ranges",()=>expect(parsePageSelection("5, 1, 3-5", 6)).toEqual([1,3,4,5]));
  it("rejects invalid bounds and excessive requests",()=>{for(const input of ["0", "4-2", "7", "2.5", "1-31"])expect(()=>parsePageSelection(input,input==="1-31"?40:6)).toThrow();});
});
