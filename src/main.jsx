import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { assertAppIdentity } from './utils/assertAppIdentity.js'
import { bindAppVh } from './utils/appVh.js'
import { reachMetrikaGoal } from './utils/metrika.js'
import './index.css'
import App from './App.jsx'

document.addEventListener('click', (event) => {
  const target = event.target instanceof Element ? event.target : event.target?.parentElement
  if (target?.closest?.('a[href^="tel:"]')) reachMetrikaGoal('phone_click')
})

if (assertAppIdentity('client')) {
  bindAppVh()
  createRoot(document.getElementById('root')).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}
