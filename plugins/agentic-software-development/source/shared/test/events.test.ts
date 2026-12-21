import { expect, test } from "bun:test"
import { changeGen, emitChange } from "../questions/events.ts"

test("every announced change bumps the generation at once, before the batched event goes out", () => {
  const g = changeGen()
  emitChange("runs")
  expect(changeGen()).toBe(g + 1)
  emitChange("questions")
  expect(changeGen()).toBe(g + 2)
})
