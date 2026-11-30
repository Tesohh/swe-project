import { expect, test } from "@playwright/test"
import { PASSWORD, login, newPage, register, unique } from "./helpers"

test("login from the login page greets the user", async ({ browser }) => {
	const name = unique("user")
	await register(await newPage(browser), name)

	const page = await newPage(browser)
	await login(page, name)
	await expect(page).toHaveURL(/\/$/)
	await expect(page.getByRole("heading", { name: `Hello, ${name}` })).toBeVisible()
})

test("wrong password stays on the login page", async ({ browser }) => {
	const name = unique("user")
	await register(await newPage(browser), name)

	const page = await newPage(browser)
	const response = page.waitForResponse("**/api/auth/token")
	await login(page, name, `${PASSWORD}-wrong`)
	expect((await response).ok()).toBe(false)

	await expect(page).toHaveURL(/\/auth\/login$/)
	await expect(page.getByRole("heading", { name: /^Hello,/ })).toHaveCount(0)
})

test("duplicate username does not register", async ({ browser }) => {
	const name = unique("user")
	await register(await newPage(browser), name)

	const page = await newPage(browser)
	await page.goto("/auth/register")
	await page.getByLabel("Username").fill(name)
	await page.getByLabel("Password").fill(PASSWORD)
	const response = page.waitForResponse("**/api/auth/signup")
	await page.getByRole("button", { name: "Sign up" }).click()
	expect((await response).status()).toBe(409)

	await expect(page).toHaveURL(/\/auth\/register$/)
	await expect(page.getByRole("heading", { name: /^Hello,/ })).toHaveCount(0)
})

test("sign up and login buttons link the two pages", async ({ page }) => {
	await page.goto("/auth/login")
	await page.getByRole("button", { name: "Sign up" }).click()
	await expect(page).toHaveURL(/\/auth\/register$/)
	await expect(page.getByText("Signup", { exact: true })).toBeVisible()

	await page.getByRole("button", { name: "Login" }).click()
	await expect(page).toHaveURL(/\/auth\/login$/)
	await expect(page.getByRole("button", { name: "Sign up" })).toBeVisible()
})

test("logged in user who opens the login page goes home", async ({ page }) => {
	const name = unique("user")
	await register(page, name)

	await page.goto("/auth/login")
	await expect(page).toHaveURL(/\/$/)
	await expect(page.getByRole("heading", { name: `Hello, ${name}` })).toBeVisible()
})

test("logout returns to the join view and a reload stays logged out", async ({ page }) => {
	await register(page, unique("user"))

	await page.getByRole("button", { name: "Logout" }).click()
	await expect(page.getByText("Join a room by scanning a")).toBeVisible()

	await page.reload()
	await expect(page.getByText("Join a room by scanning a")).toBeVisible()
	await expect(page.getByRole("heading", { name: /^Hello,/ })).toHaveCount(0)
})

test("session survives a reload", async ({ page }) => {
	const name = unique("user")
	await register(page, name)

	await page.reload()
	await expect(page.getByRole("heading", { name: `Hello, ${name}` })).toBeVisible()
})
