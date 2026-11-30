export async function load({ params, fetch }) {
	const roomId = params.id

	const roomResponse = await fetch(`/api/room/${roomId}`, { method: "GET" })
	if (!roomResponse.ok) {
		return { room: null, queue: null, error: "Room not found" }
	}
	const room = await roomResponse.json()

	// guests have no login: the guest session cookie is set by this call
	const queueResponse = await fetch(`/api/room/${roomId}/queue`, { method: "GET" })
	if (!queueResponse.ok) {
		return { room, queue: null, error: "Queue not found" }
	}
	const queue = await queueResponse.json()

	return { room, queue, error: null }
}
