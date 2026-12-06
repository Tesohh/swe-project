import { expect, type Browser, type Page } from "@playwright/test"

export const PASSWORD = "e2e-password"

export function unique(prefix: string): string {
	return `${prefix}-${Math.random().toString(36).slice(2, 12)}`
}

// a separate context has its own cookies, so each user is a different person
export async function newPage(browser: Browser): Promise<Page> {
	return (await browser.newContext()).newPage()
}

export async function register(page: Page, name: string) {
	await page.goto("/auth/register")
	await page.getByLabel("Username").fill(name)
	await page.getByLabel("Password").fill(PASSWORD)
	await page.getByRole("button", { name: "Sign up" }).click()
	await expect(page.getByRole("heading", { name: `Hello, ${name}` })).toBeVisible()
}

export async function login(page: Page, name: string, password = PASSWORD) {
	await page.goto("/auth/login")
	await page.getByLabel("Username").fill(name)
	await page.getByLabel("Password").fill(password)
	await page.getByRole("button", { name: "Login" }).click()
}

export async function createRoom(page: Page, name: string): Promise<string> {
	await page.getByRole("button", { name: "New Room" }).click()
	await page.getByLabel("Room name").fill(name)
	await page.getByRole("button", { name: "Create" }).click()
	await page.getByRole("link", { name }).click()
	await expect(page).toHaveURL(/\/room\/\d+$/)
	return page.url().split("/").pop()!
}

export async function addSong(page: Page, n: number) {
	await page.getByPlaceholder("Youtube URL").fill(`http://media/tone-${n}.mp3`)
	await page.getByRole("button", { name: "Add" }).click()
}
