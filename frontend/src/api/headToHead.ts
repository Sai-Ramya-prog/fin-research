/**
 * src/api/headToHead.ts
 * Head to head: who is better at what for two analysed reports.
 * The winners are decided by the backend in code; the AI only writes the reasons.
 */

import { api } from './client'

export type Winner = 'a' | 'b' | 'even' | 'none'

export interface HeadToHeadSide { document_id: string; company: string; year: number | null }
export interface HeadToHeadArea { key: string; label: string; winner: Winner; lead: 'clear' | 'slight' | null; why: string }
export interface HeadToHeadNotes { strengths: string[]; watch_outs: string[] }

export interface HeadToHead {
  a: HeadToHeadSide
  b: HeadToHeadSide
  bottom_line: string
  areas: HeadToHeadArea[]
  tally: { a: number; b: number; even: number }
  a_notes: HeadToHeadNotes
  b_notes: HeadToHeadNotes
  ai: boolean
  notice: string | null
  cached: boolean
  model: string | null
}

export const compareTwo = (documentA: string, documentB: string, regenerate = false) =>
  api.post<HeadToHead>('/compare/head-to-head', { document_a: documentA, document_b: documentB, regenerate })
