import type { Song } from "$lib/song"

export interface QueueEntry {
	id: number
	song_id: number
	state: string
	position: number | null
	added_by: string | null
	played_at: string | null
	score: number
	my_vote: number | null
	playable: boolean
	song: Song
}

export interface QueueView {
	order: QueueEntry[]
	pending: QueueEntry[]
	history: QueueEntry[]
	banned: number[]
}

export type VoteDirection = "up" | "down"

// no login is needed: the backend sets a guest session cookie on first contact

/** returns the queue of roomId, or null on failure */
export async function getQueue(roomId: number | string): Promise<QueueView | null> {
	const response = await fetch(`/api/room/${roomId}/queue`, { headers: { Accept: "application/json" } })
	if (!response.ok) return null
	return (await response.json()) as QueueView
}

/** returns the new entry, or an error message */
export async function requestSong(roomId: number | string, query: string): Promise<{ entry: QueueEntry } | { error: string }> {
	const response = await fetch(`/api/room/${roomId}/queue/request`, {
		method: "POST",
		headers: { Accept: "application/json", "Content-Type": "application/json" },
		body: JSON.stringify({ query })
	})
	const data = await response.json().catch(() => ({}))
	if (response.ok) return { entry: data.entry as QueueEntry }
	return { error: typeof data.detail === "string" ? data.detail : "Failed to request the song" }
}

/** TEMP: accepts a requested entry. Only the host can do it, so a guest gets false */
export async function tempAccept(roomId: number | string, entryId: number): Promise<boolean> {
	const response = await fetch(`/api/room/${roomId}/queue/temp_accept/${entryId}`, { method: "PUT" })
	return response.ok
}

/** votes entryId. A second vote in the same direction clears the vote. Returns true on success */
export async function voteEntry(roomId: number | string, entry: QueueEntry, direction: VoteDirection): Promise<boolean> {
	const same = (direction === "up" ? 1 : -1) === entry.my_vote
	const url = `/api/room/${roomId}/queue/vote/${entry.id}`
	const response = same ? await fetch(url, { method: "DELETE" }) : await fetch(`${url}?direction=${direction}`, { method: "PUT" })
	return response.ok
}
