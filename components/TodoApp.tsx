"use client";

import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError, apiRequest } from "@/lib/api";

type List = { id: string; name: string; openCount: number };
type Item = { id: string; text: string; done: boolean };
type Filter = "all" | "open" | "done";

export default function TodoApp() {
  const [lists, setLists] = useState<List[]>([]);
  const [active, setActive] = useState("");
  const [items, setItems] = useState<Item[]>([]);
  const [itemsListId, setItemsListId] = useState("");
  const [newList, setNewList] = useState("");
  const [newItem, setNewItem] = useState("");
  const [rename, setRename] = useState("");
  const [editing, setEditing] = useState("");
  const [editText, setEditText] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const router = useRouter();
  const current = lists.find((list) => list.id === active);
  const currentItems = useMemo(
    () => (itemsListId === active ? items : []),
    [active, items, itemsListId],
  );

  const request = useCallback(
    async <T,>(url: string, options: RequestInit = {}): Promise<T> => {
      try {
        return await apiRequest<T>(url, options);
      } catch (requestError) {
        if (requestError instanceof ApiError && requestError.status === 401) {
          router.replace("/login");
          router.refresh();
        }
        throw requestError;
      }
    },
    [router],
  );

  useEffect(() => {
    let cancelled = false;
    void request<{ lists: List[] }>("/api/lists")
      .then((data) => {
        if (!cancelled) {
          setLists(data.lists);
          setActive((previous) =>
            data.lists.some((list) => list.id === previous)
              ? previous
              : (data.lists[0]?.id ?? ""),
          );
        }
      })
      .catch((loadError: unknown) => {
        if (!cancelled) {
          setError(loadError instanceof Error ? loadError.message : "Unable to load lists.");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [request]);

  useEffect(() => {
    let cancelled = false;
    if (active) {
      void request<{ items: Item[] }>(`/api/lists/${active}/items`)
        .then((data) => {
          if (!cancelled) {
            setItems(data.items);
            setItemsListId(active);
          }
        })
        .catch((loadError: unknown) => {
          if (!cancelled) {
            setError(loadError instanceof Error ? loadError.message : "Unable to load tasks.");
          }
        });
    }
    return () => {
      cancelled = true;
    };
  }, [active, request]);

  const visibleItems = useMemo(
    () =>
      currentItems.filter(
        (item) =>
          filter === "all" || (filter === "open" && !item.done) || (filter === "done" && item.done),
      ),
    [currentItems, filter],
  );
  const doneCount = currentItems.filter((item) => item.done).length;

  async function act(action: () => Promise<void>) {
    setError("");
    setBusy(true);
    try {
      await action();
    } catch (actionError) {
      setError(actionError instanceof Error ? actionError.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  function refreshItems(nextItems: Item[]) {
    setItems(nextItems);
    setItemsListId(active);
    setLists((previous) =>
      previous.map((list) =>
        list.id === active
          ? { ...list, openCount: nextItems.filter((item) => !item.done).length }
          : list,
      ),
    );
  }

  async function addList(event: FormEvent) {
    event.preventDefault();
    if (!newList.trim()) return;
    await act(async () => {
      const data = await request<{ list: List }>("/api/lists", {
        method: "POST",
        body: JSON.stringify({ name: newList }),
      });
      setLists((previous) => [data.list, ...previous]);
      setActive(data.list.id);
      setNewList("");
    });
  }

  async function renameList() {
    if (!current || !rename.trim()) return;
    await act(async () => {
      const data = await request<{ list: List }>(`/api/lists/${active}`, {
        method: "PATCH",
        body: JSON.stringify({ name: rename }),
      });
      setLists((previous) =>
        previous.map((list) => (list.id === active ? { ...list, name: data.list.name } : list)),
      );
      setRename("");
    });
  }

  async function deleteList() {
    if (!current || !window.confirm(`Delete “${current.name}” and all its items? This cannot be undone.`)) {
      return;
    }
    await act(async () => {
      await request<{ message: string }>(`/api/lists/${active}`, { method: "DELETE" });
      const remainingLists = lists.filter((list) => list.id !== active);
      setLists(remainingLists);
      setActive(remainingLists[0]?.id ?? "");
      setItemsListId("");
    });
  }

  async function addItem(event: FormEvent) {
    event.preventDefault();
    if (!newItem.trim() || !active) return;
    await act(async () => {
      const data = await request<{ item: Item }>(`/api/lists/${active}/items`, {
        method: "POST",
        body: JSON.stringify({ text: newItem }),
      });
      refreshItems([...currentItems, data.item]);
      setNewItem("");
    });
  }

  async function toggleItem(item: Item) {
    await act(async () => {
      const data = await request<{ item: Item }>(`/api/lists/${active}/items/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ done: !item.done }),
      });
      refreshItems(
        currentItems
          .map((currentItem) => (currentItem.id === item.id ? data.item : currentItem))
          .sort((first, second) => Number(first.done) - Number(second.done)),
      );
    });
  }

  async function saveEdit(item: Item) {
    if (!editText.trim()) return;
    await act(async () => {
      const data = await request<{ item: Item }>(`/api/lists/${active}/items/${item.id}`, {
        method: "PATCH",
        body: JSON.stringify({ text: editText }),
      });
      refreshItems(currentItems.map((currentItem) => (currentItem.id === item.id ? data.item : currentItem)));
      setEditing("");
    });
  }

  async function deleteItem(item: Item) {
    await act(async () => {
      await request<{ message: string }>(`/api/lists/${active}/items/${item.id}`, {
        method: "DELETE",
      });
      refreshItems(currentItems.filter((currentItem) => currentItem.id !== item.id));
    });
  }

  async function logout() {
    await act(async () => {
      await request<{ message: string }>("/api/auth/logout", { method: "POST" });
      router.replace("/login");
      router.refresh();
    });
  }

  return (
    <main className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="grid h-9 w-9 place-items-center rounded-xl bg-blue-700 text-lg font-bold text-white">
              ✓
            </div>
            <span className="text-xl font-bold tracking-tight text-slate-900">Donezo</span>
          </div>
          <button
            onClick={logout}
            disabled={busy}
            className="rounded-lg px-4 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-100 disabled:opacity-50"
          >
            Sign out ↗
          </button>
        </div>
      </header>

      <div className="mx-auto grid max-w-7xl gap-6 px-5 py-8 lg:grid-cols-[280px_1fr]">
        <aside className="rounded-2xl border border-slate-200 bg-white p-5">
          <div className="mb-5 flex items-center justify-between">
            <h2 className="font-bold text-slate-900">My lists</h2>
            <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-500">
              {lists.length}
            </span>
          </div>
          <form onSubmit={addList} className="mb-5 flex gap-2">
            <input
              value={newList}
              onChange={(event) => setNewList(event.target.value)}
              maxLength={80}
              placeholder="New list name"
              aria-label="New list name"
              className="min-w-0 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-blue-500"
            />
            <button
              disabled={busy || !newList.trim()}
              aria-label="Create list"
              className="rounded-lg bg-blue-700 px-3 text-white disabled:opacity-40"
            >
              +
            </button>
          </form>
          <div className="space-y-1">
            {lists.map((list) => (
              <button
                key={list.id}
                onClick={() => setActive(list.id)}
                disabled={busy}
                className={`flex w-full items-center justify-between rounded-xl px-3 py-3 text-left text-sm ${
                  active === list.id
                    ? "bg-blue-50 font-semibold text-blue-800"
                    : "text-slate-600 hover:bg-slate-50"
                }`}
              >
                <span className="truncate">▤ {list.name}</span>
                <span
                  className={`ml-2 rounded-full px-2 py-0.5 text-xs ${
                    active === list.id ? "bg-white" : "bg-slate-100"
                  }`}
                >
                  {list.openCount}
                </span>
              </button>
            ))}
          </div>
          {!lists.length && !loading && (
            <p className="py-5 text-center text-sm text-slate-400">Your lists will appear here.</p>
          )}
        </aside>

        <section className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5 sm:p-8">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <p className="text-sm font-semibold uppercase tracking-widest text-blue-700">
                Your workspace
              </p>
              <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900">
                {current?.name || "Your tasks"}
              </h1>
              <p className="mt-2 text-sm text-slate-500">
                {currentItems.length - doneCount} tasks to focus on · {doneCount} completed
              </p>
            </div>
            {current && (
              <div className="flex gap-2">
                <button
                  onClick={() => setRename(current.name)}
                  disabled={busy}
                  className="rounded-lg border border-slate-200 px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
                >
                  Rename
                </button>
                <button
                  onClick={deleteList}
                  disabled={busy}
                  className="rounded-lg border border-red-100 px-3 py-2 text-sm font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
                >
                  Delete
                </button>
              </div>
            )}
          </div>

          {rename !== "" && (
            <div className="mt-5 flex gap-2">
              <input
                autoFocus
                value={rename}
                onChange={(event) => setRename(event.target.value)}
                maxLength={80}
                aria-label="Renamed list"
                className="min-w-0 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm"
              />
              <button
                onClick={renameList}
                disabled={busy || !rename.trim()}
                className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
              >
                Save
              </button>
              <button
                onClick={() => setRename("")}
                disabled={busy}
                className="rounded-lg px-3 text-sm text-slate-500"
              >
                Cancel
              </button>
            </div>
          )}

          {error && (
            <p role="alert" className="mt-5 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
              {error}
            </p>
          )}

          {current && (
            <form onSubmit={addItem} className="mt-8 flex gap-2">
              <input
                value={newItem}
                onChange={(event) => setNewItem(event.target.value)}
                maxLength={240}
                placeholder="What needs to get done?"
                aria-label="New task"
                className="min-w-0 flex-1 rounded-xl border border-slate-200 px-4 py-3 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-50"
              />
              <button
                disabled={busy || !newItem.trim()}
                className="rounded-xl bg-blue-700 px-5 font-semibold text-white hover:bg-blue-800 disabled:opacity-40"
              >
                Add task
              </button>
            </form>
          )}

          {current && (
            <div className="mt-7 flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="flex gap-1">
                {(["all", "open", "done"] as Filter[]).map((nextFilter) => (
                  <button
                    key={nextFilter}
                    onClick={() => setFilter(nextFilter)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-semibold capitalize ${
                      filter === nextFilter ? "bg-slate-900 text-white" : "text-slate-500 hover:bg-slate-100"
                    }`}
                  >
                    {nextFilter}
                  </button>
                ))}
              </div>
              <span className="text-xs text-slate-400">{currentItems.length} total</span>
            </div>
          )}

          {loading ? (
            <p className="py-16 text-center text-slate-400">Loading your workspace…</p>
          ) : !current ? (
            <div className="py-20 text-center">
              <div className="text-4xl">✦</div>
              <h3 className="mt-4 text-lg font-bold text-slate-800">Start with a list</h3>
              <p className="mt-2 text-sm text-slate-500">
                Create your first list to organise your tasks.
              </p>
            </div>
          ) : visibleItems.length === 0 ? (
            <div className="py-16 text-center">
              <div className="text-4xl">{filter === "done" ? "✓" : "✧"}</div>
              <h3 className="mt-3 font-semibold text-slate-800">
                {filter === "all" ? "Nothing here yet" : `No ${filter} tasks`}
              </h3>
              <p className="mt-1 text-sm text-slate-500">
                {filter === "all"
                  ? "Add a task above to get started."
                  : "Try another filter or add a new task."}
              </p>
            </div>
          ) : (
            <ul className="mt-2 divide-y divide-slate-100">
              {visibleItems.map((item) => (
                <li key={item.id} className="group flex items-center gap-3 py-4">
                  <input
                    type="checkbox"
                    checked={item.done}
                    onChange={() => toggleItem(item)}
                    disabled={busy}
                    aria-label={`Mark ${item.text} as ${item.done ? "open" : "done"}`}
                    className="h-5 w-5 shrink-0 accent-blue-700"
                  />
                  {editing === item.id ? (
                    <>
                      <input
                        autoFocus
                        value={editText}
                        onChange={(event) => setEditText(event.target.value)}
                        maxLength={240}
                        aria-label="Edit task text"
                        onKeyDown={(event) => {
                          if (event.key === "Enter") void saveEdit(item);
                          if (event.key === "Escape") setEditing("");
                        }}
                        className="min-w-0 flex-1 rounded-lg border border-blue-300 px-3 py-2 text-sm"
                      />
                      <button
                        onClick={() => void saveEdit(item)}
                        disabled={busy || !editText.trim()}
                        className="text-sm font-semibold text-blue-700 disabled:opacity-50"
                      >
                        Save
                      </button>
                      <button
                        onClick={() => setEditing("")}
                        disabled={busy}
                        className="text-sm text-slate-400"
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <>
                      <span
                        className={`min-w-0 flex-1 break-words text-sm ${
                          item.done ? "text-slate-400 line-through" : "text-slate-700"
                        }`}
                      >
                        {item.text}
                      </span>
                      <button
                        onClick={() => {
                          setEditing(item.id);
                          setEditText(item.text);
                        }}
                        disabled={busy}
                        aria-label={`Edit ${item.text}`}
                        className="rounded-md px-2 py-1 text-xs text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50"
                      >
                        Edit
                      </button>
                      <button
                        onClick={() => void deleteItem(item)}
                        disabled={busy}
                        aria-label={`Delete ${item.text}`}
                        className="rounded-md px-2 py-1 text-xs text-slate-400 hover:bg-red-50 hover:text-red-600 disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <footer className="mx-auto max-w-7xl px-5 pb-8 text-center text-xs text-slate-400">
        A clear list makes room for a clearer day.
      </footer>
    </main>
  );
}
