<script lang="ts">
	import qr from "qrcode-generator"
	import type { PageProps } from "./$types"
	import { onMount } from "svelte"
	import { Input } from "$lib/components/ui/input"
	import { Button } from "$lib/components/ui/button"
	import { getQueue, requestSong, tempAccept, voteEntry } from "$lib/queue"
	import type { QueueEntry, QueueView, VoteDirection } from "$lib/queue"
	import ThumbsUpIcon from "@lucide/svelte/icons/thumbs-up"
	import ThumbsDownIcon from "@lucide/svelte/icons/thumbs-down"

	let { data }: PageProps = $props()

	let queue = $state<QueueView | null>(data.queue)
	let songURL = $state("")
	let message = $state("")
	let qrHtml = $state("")

	const qrObj = qr(4, "L")
	qrObj.addData(document.URL)
	qrObj.make()
	qrHtml = qrObj.createImgTag(6)

	async function refresh() {
		if (data.room == null) return
		queue = (await getQueue(data.room.id)) ?? queue
	}

	// live updates: any queue event reloads the queue
	onMount(() => {
		if (data.room == null) return
		const source = new EventSource(`/api/room/${data.room.id}/events`)
		source.addEventListener("queue", () => refresh())
		return () => source.close()
	})

	async function handleSongRequest() {
		if (data.room == null || songURL.trim() === "") return
		const result = await requestSong(data.room.id, songURL.trim())
		if ("error" in result) {
			message = result.error
		} else {
			message = "Song requested"
			songURL = ""
			await tempAccept(data.room.id, result.entry.id) // TEMP: refused for guests, the host accepts later
		}
		await refresh()
	}

	async function handleVote(entry: QueueEntry, direction: VoteDirection) {
		if (data.room == null) return
		if (!(await voteEntry(data.room.id, entry, direction))) message = "Vote failed"
		await refresh()
	}
</script>

{#snippet voteBar(entry: QueueEntry)}
	<div class="flex items-center gap-2">
		<Button size="icon" variant={entry.my_vote === 1 ? "default" : "secondary"} aria-label="upvote" data-testid="upvote" onclick={() => handleVote(entry, "up")}>
			<ThumbsUpIcon size={16} />
		</Button>
		<span class="w-8 text-center font-mono" data-testid="score">{entry.score}</span>
		<Button size="icon" variant={entry.my_vote === -1 ? "default" : "secondary"} aria-label="downvote" data-testid="downvote" onclick={() => handleVote(entry, "down")}>
			<ThumbsDownIcon size={16} />
		</Button>
	</div>
{/snippet}

{#if data.room == null || queue == null}
	<div class="flex h-full w-full items-center justify-center">
		<p>{data.error}</p>
	</div>
{:else}
	<div class="flex h-full w-full flex-col items-center justify-center p-8">
		<div class="flex h-full w-full max-w-xl flex-col gap-4">
			<div class="mb-8 flex w-full items-center justify-between gap-4">
				<h1 class=" text-2xl">Room: <span class="font-bold">{data.room.name}</span></h1>
				<div class="flex flex-col items-center gap-2">
					<span class="text-lg">JOIN HERE</span>
					<div>{@html qrHtml}</div>
					<span class="font-mono text-muted-foreground">[Code: {data.room.id}]</span>
				</div>
			</div>
			<div class=" flex flex-col gap-2 border-2 border-border bg-secondary p-2">
				<p class="text-lg font-bold">Request Song</p>
				<Input placeholder="Youtube URL" bind:value={songURL}></Input>
				<Button onclick={handleSongRequest}>Add</Button>
				{#if message}
					<p class="text-sm text-muted-foreground" data-testid="message">{message}</p>
				{/if}
			</div>

			<p class="text-xl">Songs:</p>
			{#each queue.order as item, i (item.id)}
				{#if i == 0}
					<p class="text-lg">Now Playing:</p>
				{:else if i == 1}
					<p class="text-lg">In Queue:</p>
				{/if}
				<div class="flex flex-col gap-2 border-2 border-border bg-secondary p-2" data-testid="entry">
					<div class="flex items-center justify-between gap-2">
						<a href={item.song.source_url}>{item.song.title}</a>
						{@render voteBar(item)}
					</div>
					<audio src="/api/song/stream/{item.song_id}" controls></audio>
				</div>
			{/each}

			{#if queue.pending.length > 0}
				<p class="text-lg">Waiting for approval:</p>
				{#each queue.pending as item (item.id)}
					<div class="flex items-center justify-between gap-2 border-2 border-border bg-secondary p-2" data-testid="pending">
						<span>{item.song.title}</span>
						{@render voteBar(item)}
					</div>
				{/each}
			{/if}
		</div>
	</div>
{/if}
