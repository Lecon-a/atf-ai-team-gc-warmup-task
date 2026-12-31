"use client";

import {
  type FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { useRouter } from "next/navigation";
import { ApiError, apiRequest } from "@/lib/api";

type ListRole = "owner" | "editor" | "viewer";
type MemberRole = Exclude<ListRole, "owner">;
type List = { id: string; name: string; openCount: number; role: ListRole };
type Member = { userId: string; email: string; role: ListRole };
type Invitation = {
  id: string;
  email: string;
  role: MemberRole;
  expiresAt: string;
  acceptUrl?: string;
};
type Item = { id: string; text: string; done: boolean; dueDate: string | null };
type Filter = "all" | "open" | "done" | "overdue";
type SortOrder = "manual" | "dueDate" | "alphabetical";
type Theme = "light" | "dark";
const themeChangeEvent = "donezo-theme-change";

function subscribeToTheme(onChange: () => void) {
  window.addEventListener(themeChangeEvent, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(themeChangeEvent, onChange);
    window.removeEventListener("storage", onChange);
  };
}

function getThemeSnapshot(): Theme {
  return window.localStorage.getItem("donezo-theme") === "dark" ? "dark" : "light";
}

function getServerThemeSnapshot(): Theme {
  return "light";
}

function localDateString() {
  const today = new Date();
  const month = String(today.getMonth() + 1).padStart(2, "0");
  const day = String(today.getDate()).padStart(2, "0");
  return `${today.getFullYear()}-${month}-${day}`;
}

export default function TodoApp() {
  const [lists, setLists] = useState<List[]>([]);
  const [active, setActive] = useState("");
  const [items, setItems] = useState<Item[]>([]);
  const [itemsListId, setItemsListId] = useState("");
  const [newList, setNewList] = useState("");
  const [newItem, setNewItem] = useState("");
  const [newDueDate, setNewDueDate] = useState("");
  const [rename, setRename] = useState("");
  const [editing, setEditing] = useState("");
  const [editText, setEditText] = useState("");
  const [editDueDate, setEditDueDate] = useState("");
  const [shareOpen, setShareOpen] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<MemberRole>("editor");
  const [inviteExpiry, setInviteExpiry] = useState(72);
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [inviteUrl, setInviteUrl] = useState("");
  const [shareMessage, setShareMessage] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [sortOrder, setSortOrder] = useState<SortOrder>("manual");
  const theme = useSyncExternalStore(
    subscribeToTheme,
    getThemeSnapshot,
    getServerThemeSnapshot,
  );
  const [draggingItemId, setDraggingItemId] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState<"lists" | "items" | null>(null);
  const [listLoadAttempt, setListLoadAttempt] = useState(0);
  const [itemLoadAttempt, setItemLoadAttempt] = useState(0);
  const router = useRouter();
  const current = lists.find((list) => list.id === active);
  const isOwner = current?.role === "owner";
  const canEditTasks = current?.role === "owner" || current?.role === "editor";
  const currentItems = useMemo(
    () => (itemsListId === active ? items : []),
    [active, items, itemsListId],
  );
  const itemsLoading = Boolean(active) && itemsListId !== active && readError !== "items";

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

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
          setReadError(null);
          setError("");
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
          setReadError("lists");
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
  }, [listLoadAttempt, request]);

  useEffect(() => {
    let cancelled = false;
    if (active) {
      void request<{ items: Item[] }>(`/api/lists/${active}/items`)
        .then((data) => {
          if (!cancelled) {
            setItems(data.items);
            setItemsListId(active);
            setReadError(null);
            setError("");
          }
        })
        .catch((loadError: unknown) => {
          if (!cancelled) {
            setError(loadError instanceof Error ? loadError.message : "Unable to load tasks.");
            setReadError("items");
          }
        });
    }
    return () => {
      cancelled = true;
    };
  }, [active, itemLoadAttempt, request]);

  useEffect(() => {
    let cancelled = false;
    if (shareOpen && isOwner && active) {
      void request<{ members: Member[]; invitations: Invitation[] }>(
        `/api/lists/${active}/members`,
      )
        .then((data) => {
          if (!cancelled) {
            setMembers(data.members);
            setInvitations(data.invitations);
            setShareMessage("");
          }
        })
        .catch((loadError: unknown) => {
          if (!cancelled) {
            setError(
              loadError instanceof Error
                ? loadError.message
                : "Unable to load list members.",
            );
          }
        });
    }
    return () => {
      cancelled = true;
    };
  }, [active, isOwner, request, shareOpen]);

  const visibleItems = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    const filtered = currentItems.filter((item) => {
      const matchesFilter =
        filter === "all" ||
        (filter === "open" && !item.done) ||
        (filter === "done" && item.done) ||
        (filter === "overdue" &&
          !item.done &&
          Boolean(item.dueDate && item.dueDate < localDateString()));
      return matchesFilter && (!query || item.text.toLocaleLowerCase().includes(query));
    });
    if (sortOrder === "dueDate") {
      return filtered.sort((first, second) => {
        if (!first.dueDate) return second.dueDate ? 1 : 0;
        if (!second.dueDate) return -1;
        return first.dueDate.localeCompare(second.dueDate);
      });
    }
    if (sortOrder === "alphabetical") {
      return filtered.sort((first, second) => first.text.localeCompare(second.text));
    }
    return filtered;
  }, [currentItems, filter, search, sortOrder]);
  const doneCount = currentItems.filter((item) => item.done).length;
  const overdueCount = currentItems.filter(
    (item) => !item.done && item.dueDate && item.dueDate < localDateString(),
  ).length;
  const completionPercent = currentItems.length
    ? Math.round((doneCount / currentItems.length) * 100)
    : 0;

  async function act(action: () => Promise<void>) {
    setError("");
    setReadError(null);
    setBusy(true);
    try {
      await action();
    } catch (actionError) {
      setError(actionError instanceof Error ? actionError.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  function retryRead() {
    setError("");
    if (readError === "lists") {
      setLoading(true);
      setListLoadAttempt((attempt) => attempt + 1);
    } else if (readError === "items") {
      setItemLoadAttempt((attempt) => attempt + 1);
    }
    setReadError(null);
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
      setShareOpen(false);
    });
  }

  async function inviteMember(event: FormEvent) {
    event.preventDefault();
    if (!active || !inviteEmail.trim()) return;
    await act(async () => {
      const data = await request<{ invitation: Invitation }>(
        `/api/lists/${active}/invitations`,
        {
          method: "POST",
          body: JSON.stringify({
            email: inviteEmail,
            role: inviteRole,
            expiresInHours: inviteExpiry,
          }),
        },
      );
      setInvitations((previous) => [
        data.invitation,
        ...previous.filter((invitation) => invitation.email !== data.invitation.email),
      ]);
      setInviteUrl(data.invitation.acceptUrl ?? "");
      setInviteEmail("");
      setShareMessage("Invitation link created. Share it with the invited person.");
    });
  }

  async function changeMemberRole(member: Member, role: MemberRole) {
    if (!active) return;
    await act(async () => {
      await request<{ message: string }>(
        `/api/lists/${active}/members/${member.userId}`,
        { method: "PATCH", body: JSON.stringify({ role }) },
      );
      setMembers((previous) =>
        previous.map((entry) =>
          entry.userId === member.userId ? { ...entry, role } : entry,
        ),
      );
    });
  }

  async function removeMember(member: Member) {
    if (!active || member.role === "owner") return;
    if (!window.confirm(`Remove ${member.email || "this member"} from this list?`)) return;
    await act(async () => {
      await request<{ message: string }>(
        `/api/lists/${active}/members/${member.userId}`,
        { method: "DELETE" },
      );
      setMembers((previous) =>
        previous.filter((entry) => entry.userId !== member.userId),
      );
    });
  }

  async function cancelInvitation(invitation: Invitation) {
    if (!active) return;
    await act(async () => {
      await request<{ message: string }>(
        `/api/lists/${active}/invitations/${invitation.id}`,
        { method: "DELETE" },
      );
      setInvitations((previous) =>
        previous.filter((entry) => entry.id !== invitation.id),
      );
    });
  }

  async function copyInvitationLink() {
    if (!inviteUrl) return;
    await act(async () => {
      await window.navigator.clipboard.writeText(inviteUrl);
      setShareMessage("Invitation link copied.");
    });
  }

  async function addItem(event: FormEvent) {
    event.preventDefault();
    if (!newItem.trim() || !active) return;
    await act(async () => {
      const data = await request<{ item: Item }>(`/api/lists/${active}/items`, {
        method: "POST",
        body: JSON.stringify({ text: newItem, dueDate: newDueDate || null }),
      });
      refreshItems(
        [...currentItems, data.item].sort(
          (first, second) => Number(first.done) - Number(second.done),
        ),
      );
      setNewItem("");
      setNewDueDate("");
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
        body: JSON.stringify({ text: editText, dueDate: editDueDate || null }),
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

  async function clearCompletedItems() {
    if (
      !active ||
      doneCount === 0 ||
      !window.confirm(`Permanently delete all ${doneCount} completed tasks?`)
    ) {
      return;
    }
    await act(async () => {
      await request<{ deletedCount: number }>(`/api/lists/${active}/items/completed`, {
        method: "DELETE",
      });
      refreshItems(currentItems.filter((item) => !item.done));
    });
  }

  async function persistOrder(nextItems: Item[]) {
    await act(async () => {
      await request<{ message: string }>(`/api/lists/${active}/items/order`, {
        method: "PUT",
        body: JSON.stringify({ itemIds: nextItems.map((item) => item.id) }),
      });
      refreshItems(nextItems);
    });
  }

  async function moveItem(item: Item, direction: -1 | 1) {
    const index = currentItems.findIndex((currentItem) => currentItem.id === item.id);
    const target = currentItems[index + direction];
    if (!target || target.done !== item.done) return;
    const nextItems = [...currentItems];
    [nextItems[index], nextItems[index + direction]] = [
      nextItems[index + direction],
      nextItems[index],
    ];
    await persistOrder(nextItems);
  }

  async function dropItem(targetId: string) {
    const sourceIndex = currentItems.findIndex((item) => item.id === draggingItemId);
    const target = currentItems.find((item) => item.id === targetId);
    if (sourceIndex < 0 || !target || currentItems[sourceIndex].done !== target.done) return;
    const nextItems = [...currentItems];
    const [source] = nextItems.splice(sourceIndex, 1);
    const targetIndex = nextItems.findIndex((item) => item.id === targetId);
    nextItems.splice(targetIndex, 0, source);
    await persistOrder(nextItems);
  }

  async function logout() {
    await act(async () => {
      await request<{ message: string }>("/api/auth/logout", { method: "POST" });
      router.replace("/login");
      router.refresh();
    });
  }

  function toggleTheme() {
    const nextTheme = theme === "dark" ? "light" : "dark";
    window.localStorage.setItem("donezo-theme", nextTheme);
    window.dispatchEvent(new Event(themeChangeEvent));
  }

  return (
    <main className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="grid h-9 w-9 place-items-center rounded-xl bg-blue-700 text-lg font-bold text-white">
              ✓
            </div>
            <span className="text-xl font-bold tracking-tight text-slate-900">Donezo</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={toggleTheme}
              aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
              className="rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-100"
            >
              {theme === "dark" ? "☀ Light" : "☾ Dark"}
            </button>
            <button
              onClick={logout}
              disabled={busy}
              className="rounded-lg px-4 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            >
              Sign out ↗
            </button>
          </div>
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
          {!lists.length && !loading && readError !== "lists" && (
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
            {current && isOwner && (
              <div className="flex gap-2">
                <button
                  onClick={() => {
                    setShareOpen((open) => !open);
                    setInviteUrl("");
                  }}
                  disabled={busy}
                  aria-expanded={shareOpen}
                  className="rounded-lg border border-blue-200 px-3 py-2 text-sm font-medium text-blue-700 hover:bg-blue-50 disabled:opacity-50"
                >
                  {shareOpen ? "Close sharing" : "Share"}
                </button>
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

          {current && (
            <p className="mt-2 text-xs font-semibold capitalize text-slate-400">
              {current.role}
            </p>
          )}

          {shareOpen && current && isOwner && (
            <section
              aria-labelledby="share-heading"
              className="mt-6 space-y-5 rounded-xl border border-blue-100 bg-blue-50/50 p-4 sm:p-5"
            >
              <div>
                <h2 id="share-heading" className="font-bold text-slate-900">
                  Share this list
                </h2>
                <p className="mt-1 text-sm text-slate-600">
                  Invite someone by email. The link expires automatically and only works for that account.
                </p>
              </div>
              <form onSubmit={inviteMember} className="grid gap-3 sm:grid-cols-2">
                <label className="text-sm font-semibold text-slate-700 sm:col-span-2">
                  Email address
                  <input
                    type="email"
                    required
                    maxLength={254}
                    value={inviteEmail}
                    onChange={(event) => setInviteEmail(event.target.value)}
                    placeholder="collaborator@example.com"
                    className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-normal"
                  />
                </label>
                <label className="text-sm font-semibold text-slate-700">
                  Access level
                  <select
                    value={inviteRole}
                    onChange={(event) => setInviteRole(event.target.value as MemberRole)}
                    className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-normal"
                  >
                    <option value="editor">Editor — can manage tasks</option>
                    <option value="viewer">Viewer — read-only</option>
                  </select>
                </label>
                <label className="text-sm font-semibold text-slate-700">
                  Link expires
                  <select
                    value={inviteExpiry}
                    onChange={(event) => setInviteExpiry(Number(event.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-normal"
                  >
                    <option value={24}>In 24 hours</option>
                    <option value={72}>In 3 days</option>
                    <option value={168}>In 7 days</option>
                  </select>
                </label>
                <button
                  disabled={busy || !inviteEmail.trim()}
                  className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50 sm:col-span-2"
                >
                  Create invitation link
                </button>
              </form>
              {inviteUrl && (
                <div className="flex flex-wrap gap-2">
                  <input
                    readOnly
                    value={inviteUrl}
                    aria-label="Invitation link"
                    className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  />
                  <button
                    type="button"
                    onClick={copyInvitationLink}
                    disabled={busy}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-slate-700 disabled:opacity-50"
                  >
                    Copy link
                  </button>
                </div>
              )}
              {shareMessage && (
                <p role="status" className="text-sm text-blue-800">
                  {shareMessage}
                </p>
              )}
              <div>
                <h3 className="text-sm font-bold text-slate-800">People with access</h3>
                <ul className="mt-2 divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
                  {members.map((member) => (
                    <li
                      key={member.userId}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                    >
                      <span className="min-w-0 break-all text-sm text-slate-700">
                        {member.email || "Account"}{" "}
                        {member.role === "owner" && (
                          <span className="text-xs text-slate-400">(you · owner)</span>
                        )}
                      </span>
                      {member.role === "owner" ? (
                        <span className="text-xs font-semibold text-slate-500">Owner</span>
                      ) : (
                        <div className="flex items-center gap-2">
                          <label className="sr-only" htmlFor={`member-role-${member.userId}`}>
                            Role for {member.email}
                          </label>
                          <select
                            id={`member-role-${member.userId}`}
                            value={member.role}
                            disabled={busy}
                            onChange={(event) =>
                              void changeMemberRole(member, event.target.value as MemberRole)
                            }
                            className="rounded border border-slate-200 px-2 py-1 text-xs"
                          >
                            <option value="editor">Editor</option>
                            <option value="viewer">Viewer</option>
                          </select>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void removeMember(member)}
                            aria-label={`Remove ${member.email}`}
                            className="text-xs font-semibold text-red-600 disabled:opacity-50"
                          >
                            Remove
                          </button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
              {invitations.length > 0 && (
                <div>
                  <h3 className="text-sm font-bold text-slate-800">Pending invitations</h3>
                  <ul className="mt-2 space-y-2">
                    {invitations.map((invitation) => (
                      <li
                        key={invitation.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2"
                      >
                        <span className="text-sm text-slate-700">
                          {invitation.email} · {invitation.role} · expires{" "}
                          {new Date(invitation.expiresAt).toISOString().slice(0, 10)} UTC
                        </span>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void cancelInvitation(invitation)}
                          className="text-xs font-semibold text-red-600 disabled:opacity-50"
                        >
                          Cancel
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>
          )}

          {current && (
            <section aria-label="List productivity" className="mt-7 grid gap-3 sm:grid-cols-3">
              <div className="rounded-xl bg-blue-50 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-blue-800">
                  To focus on
                </p>
                <p className="mt-2 text-2xl font-bold text-slate-900">
                  {currentItems.length - doneCount}
                </p>
              </div>
              <div className="rounded-xl bg-slate-50 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Completed
                </p>
                <p className="mt-2 text-2xl font-bold text-slate-900">{doneCount}</p>
              </div>
              <div className="rounded-xl bg-red-50 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-red-700">
                  Overdue
                </p>
                <p className="mt-2 text-2xl font-bold text-slate-900">{overdueCount}</p>
              </div>
              <div className="rounded-xl border border-slate-100 p-4 sm:col-span-3">
                <div className="mb-2 flex justify-between text-xs font-semibold text-slate-600">
                  <span>List progress</span>
                  <span>{completionPercent}%</span>
                </div>
                <div
                  role="progressbar"
                  aria-label="List completion"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={completionPercent}
                  className="h-2 overflow-hidden rounded-full bg-slate-100"
                >
                  <div
                    className="h-full rounded-full bg-blue-700 transition-all"
                    style={{ width: `${completionPercent}%` }}
                  />
                </div>
              </div>
            </section>
          )}

          {rename !== "" && isOwner && (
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
            <div role="alert" className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
              {error}
              {readError && (
                <button
                  type="button"
                  onClick={retryRead}
                  className="rounded-md border border-red-200 px-3 py-1.5 font-semibold hover:bg-red-100"
                >
                  Retry
                </button>
              )}
            </div>
          )}

          {current && canEditTasks && (
            <form onSubmit={addItem} className="mt-8 flex flex-wrap gap-2">
              <input
                value={newItem}
                onChange={(event) => setNewItem(event.target.value)}
                maxLength={240}
                placeholder="What needs to get done?"
                aria-label="New task"
                disabled={busy}
                className="min-w-0 flex-1 basis-56 rounded-xl border border-slate-200 px-4 py-3 outline-none focus:border-blue-500 focus:ring-4 focus:ring-blue-50"
              />
              <input
                type="date"
                value={newDueDate}
                onChange={(event) => setNewDueDate(event.target.value)}
                aria-label="Task due date"
                disabled={busy}
                className="rounded-xl border border-slate-200 px-3 py-3 text-sm text-slate-600 outline-none focus:border-blue-500"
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
            <div className="mt-7 space-y-3 border-b border-slate-100 pb-3">
              <div className="flex flex-wrap gap-2">
                <input
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="Search tasks"
                  aria-label="Search tasks"
                  className="min-w-40 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-blue-500"
                />
                <label className="sr-only" htmlFor="task-sort">
                  Sort tasks
                </label>
                <select
                  id="task-sort"
                  value={sortOrder}
                  onChange={(event) => setSortOrder(event.target.value as SortOrder)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-600"
                >
                  <option value="manual">Custom order</option>
                  <option value="dueDate">Due date</option>
                  <option value="alphabetical">Alphabetical</option>
                </select>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap gap-1">
                  {(["all", "open", "done", "overdue"] as Filter[]).map((nextFilter) => (
                    <button
                      key={nextFilter}
                      onClick={() => setFilter(nextFilter)}
                      aria-pressed={filter === nextFilter}
                      className={`rounded-lg px-3 py-1.5 text-xs font-semibold capitalize ${
                        filter === nextFilter
                          ? "bg-slate-900 text-white"
                          : "text-slate-500 hover:bg-slate-100"
                      }`}
                    >
                      {nextFilter}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-3">
                  <span className="text-xs text-slate-400">{currentItems.length} total</span>
                  {doneCount > 0 && canEditTasks && (
                    <button
                      onClick={clearCompletedItems}
                      disabled={busy}
                      className="rounded-lg px-2 py-1.5 text-xs font-semibold text-red-600 hover:bg-red-50 disabled:opacity-50"
                    >
                      Clear completed ({doneCount})
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}

          {loading ? (
            <p role="status" aria-live="polite" className="py-16 text-center text-slate-400">
              Loading your workspace…
            </p>
          ) : readError === "lists" ? (
            <p role="status" className="py-16 text-center text-slate-500">
              Your workspace could not be loaded. Use Retry to try again.
            </p>
          ) : !current ? (
            <div className="py-20 text-center">
              <div className="text-4xl">✦</div>
              <h3 className="mt-4 text-lg font-bold text-slate-800">Start with a list</h3>
              <p className="mt-2 text-sm text-slate-500">
                Create your first list to organise your tasks.
              </p>
            </div>
          ) : itemsLoading ? (
            <p role="status" aria-live="polite" className="py-16 text-center text-slate-400">
              Loading tasks…
            </p>
          ) : readError === "items" ? (
            <p role="status" className="py-16 text-center text-slate-500">
              Tasks could not be loaded. Use Retry to try again.
            </p>
          ) : visibleItems.length === 0 ? (
            <div className="py-16 text-center">
              <div className="text-4xl">{filter === "done" ? "✓" : "✧"}</div>
              <h3 className="mt-3 font-semibold text-slate-800">
                {search.trim()
                  ? `No tasks match “${search.trim()}”`
                  : filter === "all"
                    ? "Nothing here yet"
                    : `No ${filter} tasks`}
              </h3>
              <p className="mt-1 text-sm text-slate-500">
                {search.trim()
                  ? "Try a different search."
                  : filter === "all"
                  ? "Add a task above to get started."
                  : "Try another filter or add a new task."}
              </p>
            </div>
          ) : (
            <ul className="mt-2 divide-y divide-slate-100">
              {visibleItems.map((item) => {
                const itemIndex = currentItems.findIndex(
                  (currentItem) => currentItem.id === item.id,
                );
                const showReorderControls =
                  filter === "all" && sortOrder === "manual" && !search.trim();
                const canMoveUp =
                  itemIndex > 0 && currentItems[itemIndex - 1].done === item.done;
                const canMoveDown =
                  itemIndex < currentItems.length - 1 &&
                  currentItems[itemIndex + 1].done === item.done;
                const overdue = Boolean(
                  item.dueDate && !item.done && item.dueDate < localDateString(),
                );
                return (
                  <li
                    key={item.id}
                    className={`group flex flex-wrap items-center gap-3 py-4 ${draggingItemId === item.id ? "opacity-50" : ""}`}
                    draggable={showReorderControls && canEditTasks && !busy}
                    onDragStart={(event) => {
                      setDraggingItemId(item.id);
                      event.dataTransfer.effectAllowed = "move";
                      event.dataTransfer.setData("text/plain", item.id);
                    }}
                    onDragEnd={() => setDraggingItemId("")}
                    onDragOver={(event) => {
                      if (draggingItemId) {
                        event.preventDefault();
                        event.dataTransfer.dropEffect = "move";
                      }
                    }}
                    onDrop={(event) => {
                      event.preventDefault();
                      if (draggingItemId) void dropItem(item.id);
                      setDraggingItemId("");
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={item.done}
                      onChange={() => toggleItem(item)}
                      disabled={busy || !canEditTasks}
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
                        <input
                          type="date"
                          value={editDueDate}
                          onChange={(event) => setEditDueDate(event.target.value)}
                          aria-label="Edit task due date"
                          className="rounded-lg border border-slate-200 px-2 py-2 text-xs"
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
                        {item.dueDate && (
                          <time
                            dateTime={item.dueDate}
                            className={`shrink-0 text-xs ${overdue ? "font-semibold text-red-600" : "text-slate-400"}`}
                          >
                            {overdue ? "Overdue · " : "Due "}
                            {item.dueDate}
                          </time>
                        )}
                        {showReorderControls && canEditTasks && (
                          <div className="flex shrink-0 items-center">
                            <button
                              type="button"
                              aria-label={`Move ${item.text} up`}
                              disabled={busy || !canMoveUp}
                              onClick={() => void moveItem(item, -1)}
                              className="rounded px-2 py-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30"
                            >
                              ↑
                            </button>
                            <button
                              type="button"
                              aria-label={`Move ${item.text} down`}
                              disabled={busy || !canMoveDown}
                              onClick={() => void moveItem(item, 1)}
                              className="rounded px-2 py-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30"
                            >
                              ↓
                            </button>
                          </div>
                        )}
                        {canEditTasks && (
                          <>
                            <button
                              onClick={() => {
                                setEditing(item.id);
                                setEditText(item.text);
                                setEditDueDate(item.dueDate ?? "");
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
                      </>
                    )}
                  </li>
                );
              })}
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
