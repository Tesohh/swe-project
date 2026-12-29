import { expect, test, type Page } from "@playwright/test"
import { addSong, createRoom, newPage, register, unique } from "./helpers"

// bg-primary marks the vote of this user, hover:bg-primary/80 does not count
const HIGHLIGHT = /(^|\s)bg-primary(\s|$)/

interface Entry {
	id: number
	song_id: number
	state: string
	song: { title: string }
}

// host only routes have no UI yet, so the host calls them with its own cookies
async function hostCall(page: Page, method: string, path: string) {
	const response = await page.request.fetch(path, { method })
	expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBe(true)
}

// the entry of a song, after its download
async function queueEntry(page: Page, roomId: string, title: string): Promise<Entry> {
	let entry: Entry | undefined
	await expect(async () => {
		const response = await page.request.get(`/api/room/${roomId}/queue`)
		const queue = await response.json()
		entry = [...queue.order, ...queue.pending].find((e: Entry) => e.song.title === title)
		expect(entry, `no entry ${title} in room ${roomId}`).toBeDefined()
		expect(entry!.state).not.toBe("downloading")
	}).toPass({ timeout: 30_000 })
	return entry!
}

// inference does not run, so the host must accept each song. The page has no control for that after the download
async function acceptSong(page: Page, roomId: string, n: number) {
	const entry = await queueEntry(page, roomId, `tone-${n}`)
	if (entry.state !== "requested") return
	const response = await page.request.put(`/api/room/${roomId}/queue/temp_accept/${entry.id}`)
	// 409: the page accepted the song first
	expect([200, 409]).toContain(response.status())
}

// a host room with tone-n songs already in the order
async function hostRoom(page: Page, songs: number[]): Promise<string> {
	await register(page, unique("host"))
	const roomId = await createRoom(page, unique("room"))
	for (const n of songs) {
		await addSong(page, n)
		await acceptSong(page, roomId, n)
		await expect(page.getByTestId("entry").filter({ hasText: `tone-${n}` })).toBeVisible()
	}
	return roomId
}

test("host registers, creates a room and adds a song", async ({ page }) => {
	const host = unique("host")
	const room = unique("room")

	await register(page, host)
	const roomId = await createRoom(page, room)

	await expect(page.getByRole("heading", { name: `Room: ${room}` })).toBeVisible()
	await expect(page.getByText(`[Code: ${roomId}]`)).toBeVisible()
	await expect(page.locator('img[src^="data:image"]')).toBeVisible()

	await addSong(page, 1)
	await acceptSong(page, roomId, 1)
	const entry = page.getByTestId("entry").filter({ hasText: "tone-1" })
	await expect(entry.getByRole("link", { name: "tone-1" })).toBeVisible()
	await expect(entry.locator("audio")).toHaveAttribute("src", /\/api\/song\/stream\/\d+$/)
	await expect(entry.getByTestId("score")).toHaveText("1")
})

test("guest requests and votes, host sees it live", async ({ browser }) => {
	const hostPage = await newPage(browser)
	await register(hostPage, unique("host"))
	const roomId = await createRoom(hostPage, unique("room"))

	// a guest has no account, as a phone that scans the QR code
	const guestPage = await newPage(browser)
	await guestPage.goto(`/room/${roomId}`)
	await addSong(guestPage, 2)
	await expect(guestPage.getByTestId("message")).toHaveText("Song requested")

	// only the host can accept, so the song waits for approval
	const guestPending = guestPage.getByTestId("pending").filter({ hasText: "tone-2" })
	await expect(guestPending.getByTestId("score")).toHaveText("1")

	// the host page gets the request over SSE, with no reload
	const hostPending = hostPage.getByTestId("pending").filter({ hasText: "tone-2" })
	await expect(hostPending.getByTestId("score")).toHaveText("1")

	await hostPending.getByTestId("upvote").click()
	await expect(hostPending.getByTestId("score")).toHaveText("2")
	await expect(guestPending.getByTestId("score")).toHaveText("2")

	await guestPending.getByTestId("downvote").click()
	await expect(guestPending.getByTestId("score")).toHaveText("0")
	await expect(hostPending.getByTestId("score")).toHaveText("0")
})

test("logged out user can open the login page from home", async ({ page }) => {
	await page.goto("/")
	await expect(page.getByText("Join a room by scanning a")).toBeVisible()
	await page.getByRole("link", { name: "Login" }).click()
	await expect(page).toHaveURL(/\/auth\/login$/)
})

test.describe("home", () => {
	test("logged out user joins a room by code", async ({ browser }) => {
		const hostPage = await newPage(browser)
		await register(hostPage, unique("host"))
		const room = unique("room")
		const roomId = await createRoom(hostPage, room)

		const page = await newPage(browser)
		await page.goto("/")
		await page.getByPlaceholder("Room Id").fill(roomId)
		await page.getByRole("link", { name: "Join" }).click()
		await expect(page).toHaveURL(new RegExp(`/room/${roomId}$`))
		await expect(page.getByRole("heading", { name: `Room: ${room}` })).toBeVisible()
	})

	test("room list shows only the rooms of the user", async ({ browser }) => {
		const other = await newPage(browser)
		await register(other, unique("other"))
		const otherRoom = unique("room")
		await createRoom(other, otherRoom)

		const page = await newPage(browser)
		await register(page, unique("host"))
		const open = unique("open")
		const locked = unique("locked")
		const description = unique("description")

		await page.getByRole("button", { name: "New Room" }).click()
		await page.getByLabel("Room name").fill(open)
		await page.getByLabel("Description (optional)").fill(description)
		await page.getByRole("button", { name: "Create" }).click()
		await expect(page.getByRole("link", { name: open })).toBeVisible()

		await page.getByRole("button", { name: "New Room" }).click()
		await page.getByLabel("Room name").fill(locked)
		await page.getByLabel("Password (optional)").fill("room-password")
		await page.getByRole("button", { name: "Create" }).click()

		const openLink = page.getByRole("link", { name: open })
		const lockedLink = page.getByRole("link", { name: locked })
		await expect(lockedLink).toBeVisible()
		await expect(openLink).toContainText(description)
		await expect(lockedLink.locator('[title="password protected"]')).toBeVisible()
		await expect(openLink.locator('[title="password protected"]')).toHaveCount(0)
		await expect(page.getByRole("link", { name: otherRoom })).toHaveCount(0)
	})
})

test.describe("create room dialog", () => {
	test("empty name shows an error", async ({ page }) => {
		await register(page, unique("host"))
		await page.getByRole("button", { name: "New Room" }).click()
		await page.getByRole("button", { name: "Create" }).click()
		await expect(page.getByText("Room name is required")).toBeVisible()
		await expect(page.getByRole("dialog")).toBeVisible()
	})

	test("duplicate name shows an error", async ({ page }) => {
		await register(page, unique("host"))
		const room = unique("room")
		await createRoom(page, room)

		await page.goto("/")
		await page.getByRole("button", { name: "New Room" }).click()
		await page.getByLabel("Room name").fill(room)
		await page.getByRole("button", { name: "Create" }).click()
		await expect(page.getByText("Room already exists")).toBeVisible()
		await expect(page.getByRole("dialog")).toBeVisible()
	})

	test("cancel closes the dialog and a reopen shows a clear form", async ({ page }) => {
		await register(page, unique("host"))
		await page.getByRole("button", { name: "New Room" }).click()
		await page.getByLabel("Room name").fill(unique("room"))
		await page.getByLabel("Password (optional)").fill("room-password")
		await page.getByLabel("Description (optional)").fill("some music")
		await page.getByRole("button", { name: "Cancel" }).click()
		await expect(page.getByRole("dialog")).toHaveCount(0)

		await page.getByRole("button", { name: "New Room" }).click()
		await expect(page.getByLabel("Room name")).toHaveValue("")
		await expect(page.getByLabel("Password (optional)")).toHaveValue("")
		await expect(page.getByLabel("Description (optional)")).toHaveValue("")
	})
})

test.describe("room page", () => {
	test("unknown room id shows room not found", async ({ page }) => {
		await page.goto("/room/999999999")
		await expect(page.getByText("Room not found")).toBeVisible()
		await expect(page.getByPlaceholder("Youtube URL")).toHaveCount(0)
	})

	test("a url with no scheme shows the songs error", async ({ browser }) => {
		const roomId = await hostRoom(await newPage(browser), [])
		const page = await newPage(browser)
		await page.goto(`/room/${roomId}`)
		await page.getByPlaceholder("Youtube URL").fill("youtube.com/watch?v=x")
		await page.getByRole("button", { name: "Add" }).click()
		await expect(page.getByTestId("message")).toHaveText("A song url must start with http:// or https://")
	})

	test("a missing source shows the songs error", async ({ browser }) => {
		const roomId = await hostRoom(await newPage(browser), [])
		const page = await newPage(browser)
		await page.goto(`/room/${roomId}`)
		await page.getByPlaceholder("Youtube URL").fill("http://media/missing.mp3")
		await page.getByRole("button", { name: "Add" }).click()
		await expect(page.getByTestId("message")).toHaveText(/^Cannot read song from http:\/\/media\/missing\.mp3/)
		await expect(page.getByTestId("pending")).toHaveCount(0)
	})

	test("an empty request sends nothing", async ({ browser }) => {
		const roomId = await hostRoom(await newPage(browser), [])
		const page = await newPage(browser)
		await page.goto(`/room/${roomId}`)

		const requests: string[] = []
		page.on("request", (request) => {
			if (request.url().includes("/queue/request")) requests.push(request.url())
		})
		await page.getByRole("button", { name: "Add" }).click()
		await page.getByPlaceholder("Youtube URL").fill("   ")
		await page.getByRole("button", { name: "Add" }).click()

		// give a request the time to start, if the page sends one
		await page.waitForTimeout(1000)
		expect(requests).toEqual([])
		await expect(page.getByTestId("message")).toHaveCount(0)
	})

	test("two host songs show under now playing and in queue", async ({ page }) => {
		await hostRoom(page, [1, 2])

		const entries = page.getByTestId("entry")
		await expect(entries).toHaveCount(2)
		await expect(entries.nth(0)).toContainText("tone-1")
		await expect(entries.nth(1)).toContainText("tone-2")
		await expect(page.getByText("Now Playing:")).toBeVisible()
		await expect(page.getByText("In Queue:")).toBeVisible()
	})

	test("a click on the same vote again clears it", async ({ page }) => {
		await hostRoom(page, [1])
		const entry = page.getByTestId("entry").filter({ hasText: "tone-1" })
		const upvote = entry.getByTestId("upvote")
		const downvote = entry.getByTestId("downvote")

		// the request of the host is an upvote
		await expect(entry.getByTestId("score")).toHaveText("1")
		await expect(upvote).toHaveClass(HIGHLIGHT)

		await upvote.click()
		await expect(entry.getByTestId("score")).toHaveText("0")
		await expect(upvote).not.toHaveClass(HIGHLIGHT)

		await downvote.click()
		await expect(entry.getByTestId("score")).toHaveText("-1")
		await expect(downvote).toHaveClass(HIGHLIGHT)

		await downvote.click()
		await expect(entry.getByTestId("score")).toHaveText("0")
		await expect(downvote).not.toHaveClass(HIGHLIGHT)
		await expect(upvote).not.toHaveClass(HIGHLIGHT)
	})

	test("a guest vote stays after a reload", async ({ browser }) => {
		const roomId = await hostRoom(await newPage(browser), [1])

		const page = await newPage(browser)
		await page.goto(`/room/${roomId}`)
		const entry = page.getByTestId("entry").filter({ hasText: "tone-1" })
		await entry.getByTestId("upvote").click()
		await expect(entry.getByTestId("score")).toHaveText("2")

		await page.reload()
		await expect(entry.getByTestId("score")).toHaveText("2")
		await expect(entry.getByTestId("upvote")).toHaveClass(HIGHLIGHT)
	})

	test("host accept updates the guest page live", async ({ browser }) => {
		const hostPage = await newPage(browser)
		const roomId = await hostRoom(hostPage, [])

		const guestPage = await newPage(browser)
		await guestPage.goto(`/room/${roomId}`)
		await addSong(guestPage, 3)
		await expect(guestPage.getByTestId("pending").filter({ hasText: "tone-3" })).toBeVisible()

		const entry = await queueEntry(hostPage, roomId, "tone-3")
		await hostCall(hostPage, "PUT", `/api/room/${roomId}/queue/temp_accept/${entry.id}`)

		await expect(guestPage.getByTestId("entry").filter({ hasText: "tone-3" })).toBeVisible()
		await expect(guestPage.getByTestId("pending")).toHaveCount(0)
	})

	test("host next updates the guest page live", async ({ browser }) => {
		const hostPage = await newPage(browser)
		const roomId = await hostRoom(hostPage, [1, 2])

		const guestPage = await newPage(browser)
		await guestPage.goto(`/room/${roomId}`)
		const entries = guestPage.getByTestId("entry")
		await expect(entries).toHaveCount(2)

		// the first next starts tone-1, the second one ends it and starts tone-2
		await hostCall(hostPage, "PUT", `/api/room/${roomId}/queue/next`)
		await hostCall(hostPage, "PUT", `/api/room/${roomId}/queue/next`)

		await expect(entries).toHaveCount(1)
		await expect(entries.nth(0)).toContainText("tone-2")
		await expect(guestPage.getByText("Now Playing:")).toBeVisible()
		await expect(guestPage.getByText("In Queue:")).toHaveCount(0)
	})

	test("host ban updates the guest page live and blocks a new request", async ({ browser }) => {
		const hostPage = await newPage(browser)
		const roomId = await hostRoom(hostPage, [2])

		const guestPage = await newPage(browser)
		await guestPage.goto(`/room/${roomId}`)
		const guestEntry = guestPage.getByTestId("entry").filter({ hasText: "tone-2" })
		await expect(guestEntry).toBeVisible()

		const entry = await queueEntry(hostPage, roomId, "tone-2")
		await hostCall(hostPage, "PUT", `/api/room/${roomId}/queue/ban/${entry.song_id}`)
		await expect(guestEntry).toHaveCount(0)

		await addSong(guestPage, 2)
		await expect(guestPage.getByTestId("message")).toHaveText("Song is banned in this room")
		await expect(guestPage.getByTestId("pending")).toHaveCount(0)
	})

	// the page ignores the room deleted event, so it keeps the old queue
	test.fixme("an open room page reacts when the room is deleted", async ({ browser }) => {
		const hostPage = await newPage(browser)
		const roomId = await hostRoom(hostPage, [])

		const guestPage = await newPage(browser)
		await guestPage.goto(`/room/${roomId}`)
		await expect(guestPage.getByPlaceholder("Youtube URL")).toBeVisible()

		await hostCall(hostPage, "DELETE", `/api/room/delete/${roomId}`)
		await expect(guestPage.getByText("Room not found")).toBeVisible()
	})
})
