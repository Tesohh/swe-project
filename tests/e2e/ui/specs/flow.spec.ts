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
	await expect(page.locator("#placeholder img")).toBeVisible()

	await page.getByPlaceholder("Youtube URL").fill("http://media/tone-1.mp3")
	const accepted = page.waitForResponse((r) => r.url().includes("/queue/temp_accept/") && r.ok())
	await page.getByRole("button", { name: "Add" }).click()
	await accepted

	// the room page does not update live yet, so it loads again
	await page.reload()
	await expect(page.getByRole("link", { name: "tone-1" })).toBeVisible()
	await expect(page.locator("audio")).toHaveAttribute("src", /\/api\/song\/stream\/\d+$/)
})

test("guest sees the queue of the host", async ({ browser }) => {
	const hostPage = await (await browser.newContext()).newPage()
	await register(hostPage, unique("host"))
	const roomId = await createRoom(hostPage, unique("room"))
	await hostPage.getByPlaceholder("Youtube URL").fill("http://media/tone-2.mp3")
	const accepted = hostPage.waitForResponse((r) => r.url().includes("/queue/temp_accept/") && r.ok())
	await hostPage.getByRole("button", { name: "Add" }).click()
	await accepted

	const guestPage = await (await browser.newContext()).newPage()
	await register(guestPage, unique("guest"))
	await guestPage.goto(`/room/${roomId}`)
	await expect(guestPage.getByRole("link", { name: "tone-2" })).toBeVisible()
})

test("logged out user can open the login page from home", async ({ page }) => {
	await page.goto("/")
	await expect(page.getByText("Join a room by scanning a")).toBeVisible()
	await page.getByRole("link", { name: "Login" }).click()
	await expect(page).toHaveURL(/\/auth\/login$/)
})
