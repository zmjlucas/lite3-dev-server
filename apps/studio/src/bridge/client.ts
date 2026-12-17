import { invoke } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'

export type Profile = { name: string; host: string; port: number; jump?: string | null; url?: string | null; direct: boolean; constraints?: Record<string, unknown> }
export type ArmOutcome = {
  id: string; phase: string; reason?: string | null; code?: string | null
  target?: Record<string, number> | null; measured?: Record<string, number> | null
  tolerance?: number | null; joint?: string | null
}
export type StudioState = {
  profile: Profile | null; profiles: Profile[]; connected: boolean; controlling: boolean
  status: any; sources: any[]; sdk: string; service: string | null
  recording: string | null; reviewing: boolean; busy: string | null; error?: string
  controlCompatible: boolean; cameraCompatible: boolean; target: Record<string, number>
  armHistory?: ArmOutcome[]; pendingArm?: boolean
  sequence?: any; evidence?: any; cursor?: number; progress?: any
  exportSettings?: { strict: boolean; tolerance: {value: number}; completion_frequency: number }
  path?: string; modified?: boolean; recent?: string[]; reviewInfo?: any; recordInfo?: any
}
export type Message = { event?: string; request_id?: number; error?: string; data?: any; media?: string; [key: string]: any }
const pending = new Map<number, {resolve: (value: any) => void; reject: (reason: Error) => void}>()
const observers = new Set<(message: Message) => void>()
let id = 0
let ready: Promise<unknown> | undefined

export function receive(message: Message) {
  if (message.request_id != null) {
    const entry = pending.get(message.request_id)
    pending.delete(message.request_id)
    if (message.error) entry?.reject(new Error(message.error))
    else entry?.resolve(message.data)
    return
  }
  if (message.event === 'exit') {
    for (const item of pending.values()) item.reject(new Error('SDK process exited'))
    pending.clear()
  }
  for (const fn of observers) fn(message)
}

function start() {
  ready ??= listen<Message>('studio-event', e => receive(e.payload))
  return ready
}

export function subscribe(fn: (message: Message) => void) {
  observers.add(fn)
  void start()
  return () => { observers.delete(fn) }
}

export async function call<T = any>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  await start()
  const request_id = ++id
  return new Promise<T>((resolve, reject) => {
    pending.set(request_id, {resolve, reject})
    const line = JSON.stringify({request_id, method, params})
    invoke('request', {line}).catch(error => {
      pending.delete(request_id)
      reject(new Error(String(error)))
    })
  })
}

export function frame(key: string) {
  return invoke<ArrayBuffer>('frame', {key})
}
