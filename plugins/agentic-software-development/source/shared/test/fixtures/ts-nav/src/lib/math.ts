// Fixture for code_nav.py: TypeScript items the scanner and the compiler must agree on.
import { readFileSync } from "node:fs"

/** Adds two numbers, or joins two strings. */
export function add(a: number, b: number): number
/** The string form. */
export function add(a: string, b: string): string
export function add(a: any, b: any): any {
  const t = `sum ${a + b} {not a brace}`
  return /[{}]+/.test(t) ? a + b : a + b
}

/** Shape of a result; the brace in the return type is not the body. */
export function shape<T extends { id: string }>(x: T): { id: string; n: number } {
  return { id: x.id, n: 1 }
}

/** Doubles a number. */
export const double = (n: number): number => n * 2

/** Parses a config file. Returns the empty object for an empty file. */
export const parseConfig = async (path: string): Promise<Record<string, unknown>> => {
  const raw = readFileSync(path, "utf8")
  return raw ? JSON.parse(raw) : {}
}

export const LIMIT = 10

/** A running total. */
export class Calc {
  /** The total so far. */
  private sum = 0
  #hidden = "x"

  constructor(start: number) {
    this.sum = start
  }

  /** Adds `n` and returns this calculator. */
  plus(n: number): this {
    this.sum = add(this.sum, n)
    return this
  }

  /** The current total. */
  get total(): number {
    return this.sum
  }

  set total(v: number) {
    this.sum = v
  }

  /** Resets to zero. */
  reset = (): void => {
    this.sum = 0
  }

  static of(n: number): Calc {
    return new Calc(n)
  }
}

/** Options of a run. */
export interface RunOptions {
  /** Seconds before the run stops. */
  timeout: number
  name?: string
  /** Called once per item. */
  onItem(item: string): void
}

/** An id or a name. */
export type Key = string | { id: number }

export enum Color {
  Red = "red",
  Green = "green",
}

/** Helpers grouped by name. */
export namespace Tools {
  /** Trims both ends. */
  export function trim(s: string): string {
    return s.trim()
  }
}

export default function main(): number {
  return double(add(1, 2))
}
