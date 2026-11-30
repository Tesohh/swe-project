import { expect, test, type Page } from "@playwright/test"

const PASSWORD = "e2e-password"

function unique(prefix: string): string {
	return `${prefix}-${Math.random().toString(36).slice(2, 12)}`
}

async function register(page: Page, name: string) {
	await page.goto("/auth/register")
	await page.getByLabel("Username").fill(name)
	await page.getByLabel("Password").fill(PASSWORD)
	await page.getByRole("button", { name: "Sign up" }).click()
	await expect(page.getByRole("heading", { name: `Hello, ${name}` })).toBeVisible()
}

async function createRoom(page: Page, name: string): Promise<string> {
	await page.getByRole("button", { name: "New Room" }).click()
	await page.getByLabel("Room name").fill(name)
	await page.getByRole("button", { name: "Create" }).click()
	await page.getByRole("link", { name }).click()
	await expect(page).toHaveURL(/\/room\/\d+$/)
	return page.url().split("/").pop()!
}

test("host registers, creates a room and adds a song", async ({ page }) => {
	const host = unique("host")
	const room = unique("room")

	await register(page, host)
	const roomId = await createRoom(page, room)

	await expect(page.getByRole("heading", { name: `Room: ${room}` })).toBeVisible()
	await expect(page.getByText(`[Code: ${roomId}]`)).toBeVisible()
	await expect(page.locator('img[src^="data:image"]')).toBeVisible()

	await page.getByPlaceholder("Youtube URL").fill("http://media/tone-1.mp3")
	await page.getByRole("button", { name: "Add" }).click()

	// the host accepts at once, so the song goes in the order
	const entry = page.getByTestId("entry").filter({ hasText: "tone-1" })
	await expect(entry.getByRole("link", { name: "tone-1" })).toBeVisible()
	await expect(entry.locator("audio")).toHaveAttribute("src", /\/api\/song\/stream\/\d+$/)
	await expect(entry.getByTestId("score")).toHaveText("1")
})

test("guest requests and votes, host sees it live", async ({ browser }) => {
	const hostPage = await (await browser.newContext()).newPage()
	await register(hostPage, unique("host"))
	const roomId = await createRoom(hostPage, unique("room"))

	// a guest has no account, as a phone that scans the QR code
	const guestPage = await (await browser.newContext()).newPage()
	await guestPage.goto(`/room/${roomId}`)
	await guestPage.getByPlaceholder("Youtube URL").fill("http://media/tone-2.mp3")
	await guestPage.getByRole("button", { name: "Add" }).click()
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
