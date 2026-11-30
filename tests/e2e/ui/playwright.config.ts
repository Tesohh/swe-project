import { defineConfig, devices } from "@playwright/test"

// the stack must run first, see tests/e2e/run.sh
export default defineConfig({
	testDir: "./specs",
	timeout: 60_000,
	expect: { timeout: 15_000 },
	retries: process.env.CI ? 1 : 0,
	reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
	use: {
		// Chromium sends the Secure auth cookie to http://localhost
		baseURL: process.env.BASE_URL ?? "http://localhost:8080",
		trace: process.env.CI ? "retain-on-failure" : "off"
	},
	projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }]
})
