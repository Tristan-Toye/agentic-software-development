import { add, Calc } from "@/lib/math"

export function useIt(): number {
  // add(9, 9) in a comment
  const s = "add(8, 8)"
  return add(2, 3) + new Calc(1).plus(add(4, 5)).total
}
