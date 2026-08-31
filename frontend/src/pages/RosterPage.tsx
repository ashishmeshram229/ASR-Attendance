/** Roster import and management. */

import { useEffect, useState } from 'react'

import { api } from '@/services/api'
import { useStore } from '@/store'
import type { RosterImportResult, RosterProfileInfo, Student } from '@/types'

export function RosterPage() {
  const groups = useStore((s) => s.groups)
  const refreshGroups = useStore((s) => s.refreshGroups)
  const setNotice = useStore((s) => s.setNotice)

  const [selected, setSelected] = useState<number | null>(null)
  const [students, setStudents] = useState<Student[]>([])
  const [profile, setProfile] = useState<RosterProfileInfo | null>(null)
  const [importResult, setImportResult] = useState<RosterImportResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [newRoll, setNewRoll] = useState('')
  const [newName, setNewName] = useState('')

  useEffect(() => {
    if (selected == null && groups.length > 0) setSelected(groups[0].id)
  }, [groups, selected])

  useEffect(() => {
    if (selected == null) return
    void (async () => {
      setStudents(await api.students(selected))
      setProfile(await api.rosterProfile(selected))
    })()
  }, [selected])

  async function handleFile(file: File) {
    setBusy(true)
    try {
      const result = await api.importRoster(file, file.name.replace(/\.[^.]+$/, ''))
      setImportResult(result)
      await refreshGroups()
      if (result.roster_group_id) setSelected(result.roster_group_id)
      setNotice(`Imported ${result.imported} students`)
    } catch (error) {
      setNotice(`Import failed: ${(error as Error).message}`)
    } finally {
      setBusy(false)
    }
  }

  async function reload() {
    if (selected == null) return
    setStudents(await api.students(selected))
    setProfile(await api.rosterProfile(selected))
    await refreshGroups()
  }

  return (
    <div className="mx-auto w-full max-w-5xl space-y-4">
      <section className="card p-5">
        <h2 className="text-lg font-bold">Import a roster</h2>
        <p className="mt-1 text-sm text-slate-400">
          CSV, TSV or XLSX. The importer looks for a roll-number column by header
          name (<code className="font-mono">Roll No.</code>,{' '}
          <code className="font-mono">roll_number</code>, …) and falls back to
          detecting the column by shape.
        </p>
        <input
          type="file"
          accept=".csv,.tsv,.xlsx,.xlsm"
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) void handleFile(file)
          }}
          className="mt-4 block w-full text-sm file:mr-4 file:rounded-lg file:border-0
                     file:bg-sky-500 file:px-4 file:py-2 file:font-semibold file:text-ink"
        />

        {importResult && (
          <div className="mt-4 space-y-2 text-sm">
            <p className="text-emerald-300">
              Imported {importResult.imported} student(s) into “{importResult.group_name}”.
            </p>
            {importResult.duplicates.length > 0 && (
              <p className="text-slate-400">
                {importResult.duplicates.length} already present, skipped.
              </p>
            )}
            {importResult.errors.length > 0 && (
              <details open className="rounded-lg border border-amber-700 bg-amber-950/40 p-3">
                <summary className="cursor-pointer font-semibold text-amber-300">
                  {importResult.errors.length} row(s) could not be imported
                </summary>
                <ul className="mt-2 space-y-1 font-mono text-xs text-amber-200">
                  {importResult.errors.slice(0, 20).map((error, i) => (
                    <li key={i}>
                      line {error.line}: “{error.value}” — {error.reason}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}
      </section>

      {groups.length > 0 && (
        <section className="card p-5">
          <div className="flex flex-wrap items-center gap-3">
            <label htmlFor="group" className="text-sm text-slate-400">
              Roster
            </label>
            <select
              id="group"
              value={selected ?? ''}
              onChange={(e) => setSelected(Number(e.target.value))}
              className="rounded-md border border-slate-700 bg-ink px-3 py-2 text-sm"
            >
              {groups.map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name} ({group.student_count})
                </option>
              ))}
            </select>
            {profile && (
              <span className="ml-auto font-mono text-xs text-slate-500">
                {profile.size} students · {profile.lengths.join(' & ')} chars ·{' '}
                {profile.pattern}
              </span>
            )}
          </div>

          {profile && <ProfileTable profile={profile} />}
        </section>
      )}

      {selected != null && (
        <section className="card p-5">
          <h2 className="text-lg font-bold">Students</h2>

          <form
            className="mt-3 flex flex-wrap gap-2"
            onSubmit={async (event) => {
              event.preventDefault()
              try {
                await api.addStudent(selected, newRoll, newName)
                setNewRoll('')
                setNewName('')
                await reload()
              } catch (error) {
                setNotice((error as Error).message)
              }
            }}
          >
            <input
              value={newRoll}
              onChange={(e) =>
                setNewRoll(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ''))
              }
              placeholder="ROLL NO"
              maxLength={8}
              aria-label="New roll number"
              className="w-40 rounded-md border border-slate-700 bg-ink px-3 py-2
                         font-mono tracking-widest"
            />
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Name"
              aria-label="New student name"
              className="min-w-0 flex-1 rounded-md border border-slate-700 bg-ink px-3 py-2"
            />
            <button type="submit" className="btn-primary" disabled={newRoll.length !== 8}>
              Add
            </button>
          </form>

          <div className="mt-4 max-h-[50vh] overflow-y-auto">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-ink-soft text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-2 py-2">Roll No</th>
                  <th className="px-2 py-2">Name</th>
                  <th className="px-2 py-2" />
                </tr>
              </thead>
              <tbody>
                {students.map((student) => (
                  <tr key={student.id} className="border-b border-slate-800">
                    <td className="px-2 py-1.5 font-mono">{student.roll_number}</td>
                    <td className="px-2 py-1.5 text-slate-300">{student.name}</td>
                    <td className="px-2 py-1.5 text-right">
                      <button
                        type="button"
                        aria-label={`Remove ${student.roll_number}`}
                        onClick={async () => {
                          if (student.id != null) {
                            await api.deleteStudent(student.id)
                            await reload()
                          }
                        }}
                        className="text-slate-500 hover:text-rose-300"
                      >
                        ✕
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  )
}

function ProfileTable({ profile }: { profile: RosterProfileInfo }) {
  return (
    <details className="mt-4">
      <summary className="cursor-pointer text-sm text-slate-400">
        Positional structure learned from this roster
      </summary>
      <p className="mt-2 text-xs text-slate-500">
        Learned per length, so a roster mixing 7- and 8-character roll numbers
        judges each against its own shape. Used to resolve letter/digit
        ambiguity before the roster search runs — a position that only ever
        holds digits turns a spoken “oh” into 0.
      </p>
      {profile.groups.map((group) => (
        <div key={group.length} className="mt-3">
          <p className="font-mono text-xs text-slate-400">
            {group.length}-character · {group.size} student
            {group.size === 1 ? '' : 's'} · {group.pattern}
          </p>
          <table className="mt-1 w-full text-left font-mono text-xs">
            <thead className="text-slate-500">
              <tr>
                <th className="py-1 font-normal">pos</th>
                <th className="py-1 font-normal">class</th>
                <th className="py-1 font-normal">alphabet</th>
              </tr>
            </thead>
            <tbody>
              {group.positions.map((position) => (
                <tr key={position.index}>
                  <td className="py-0.5 pr-3 text-slate-400">{position.index}</td>
                  <td className="py-0.5 pr-3 text-sky-300">
                    {position.class === 'D'
                      ? 'digit'
                      : position.class === 'L'
                        ? 'letter'
                        : 'mixed'}
                  </td>
                  <td className="py-0.5 text-slate-300">{position.alphabet}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </details>
  )
}
