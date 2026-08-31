import { useEffect, useState } from 'react'

import { Header } from '@/components/Header'
import { Toasts } from '@/components/Toasts'
import { AttendancePage } from '@/pages/AttendancePage'
import { CalibrationPage } from '@/pages/CalibrationPage'
import { RosterPage } from '@/pages/RosterPage'
import { SessionsPage } from '@/pages/SessionsPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { useStore } from '@/store'

export default function App() {
  const bootstrap = useStore((s) => s.bootstrap)
  const session = useStore((s) => s.session)
  const [view, setView] = useState('Attendance')

  useEffect(() => {
    void bootstrap()
  }, [bootstrap])

  // Land on the page that matches what the user can actually do right now.
  useEffect(() => {
    if (!session) setView((current) => (current === 'Attendance' ? 'Sessions' : current))
  }, [session])

  return (
    <div className="flex h-full flex-col">
      <Header view={view} onChangeView={setView} />
      <main className="mx-auto flex w-full max-w-[1600px] flex-1 flex-col overflow-hidden p-4">
        {view === 'Attendance' && <AttendancePage onChangeView={setView} />}
        {view === 'Roster' && <RosterPage />}
        {view === 'Sessions' && <SessionsPage onChangeView={setView} />}
        {view === 'Calibration' && <CalibrationPage />}
        {view === 'Settings' && <SettingsPage />}
      </main>
      <Toasts />
    </div>
  )
}
