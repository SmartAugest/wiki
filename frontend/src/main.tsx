import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'
import './auth.css'

type Article = { id: string; title: string; category: string; content: string; revision: number; updated_at: string }
type Summary = Omit<Article, 'content'> & { excerpt: string }
type Draft = Pick<Article, 'title' | 'category' | 'content'>
type AuthResult = { authenticated: boolean; username: string | null }
const blank: Draft = { title: '', category: '', content: '' }

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, { credentials: 'same-origin', ...options })
  if (!response.ok) {
    let message = '请求失败 (' + response.status + ')'
    try { const data = await response.json(); if (typeof data.detail === 'string') message = data.detail } catch {}
    throw new Error(message)
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}
const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
})

function App() {
  const [user, setUser] = useState<string | null>(null)
  const [authLoading, setAuthLoading] = useState(true)
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login')
  const [authName, setAuthName] = useState('')
  const [authPassword, setAuthPassword] = useState('')
  const [items, setItems] = useState<Summary[]>([])
  const [selected, setSelected] = useState<Article | null>(null)
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [categories, setCategories] = useState<string[]>([])
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft>(blank)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [clock, setClock] = useState(new Date())
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const timer = setInterval(() => setClock(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])
  useEffect(() => {
    api<AuthResult>('/auth/me').then(data => setUser(data.username))
      .catch(e => setError(e.message)).finally(() => setAuthLoading(false))
  }, [])
  useEffect(() => {
    if (!user) { setItems([]); setCategories([]); return }
    let active = true
    const params = new URLSearchParams({ q: query, category })
    api<Summary[]>('/articles?' + params).then(data => {
      if (active) setItems(data)
    }).catch(e => {
      if (active) setError(e.message)
    })
    return () => { active = false }
  }, [query, category, refresh, user])
  useEffect(() => {
    if (!user) return
    api<Summary[]>('/articles').then(data => setCategories([...new Set(data.map(d => d.category))].sort()))
      .catch(e => setError(e.message))
  }, [refresh, user])

  async function authenticate(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = await api<{ username: string }>('/auth/' + authMode,
        json('POST', { username: authName.trim(), password: authPassword }))
      setUser(result.username)
      setAuthPassword('')
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  async function logout() {
    try { await api('/auth/logout', { method: 'POST' }) }
    finally { setUser(null); setSelected(null); setEditing(null) }
  }

  async function openArticle(id: string) {
    try {
      setError('')
      setSelected(await api<Article>('/articles/' + id))
    } catch (e) { setError((e as Error).message) }
  }
  function edit(article?: Article) {
    setDraft(article ? { title: article.title, category: article.category, content: article.content } : blank)
    setEditing(article?.id || 'new')
    setError('')
  }
  async function save(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = await api<{ id: string }>(editing === 'new' ? '/articles' : '/articles/' + editing,
        json(editing === 'new' ? 'POST' : 'PUT', draft))
      setEditing(null)
      setRefresh(n => n + 1)
      await openArticle(result.id)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  async function remove() {
    if (!selected || !confirm('确定删除这篇文章？')) return
    try {
      await api('/articles/' + selected.id, { method: 'DELETE' })
      setSelected(null)
      setRefresh(n => n + 1)
    } catch (e) { setError((e as Error).message) }
  }
  async function importLocal() {
    try {
      const data: unknown = JSON.parse(localStorage.getItem('shiye_docs') || '[]')
      if (!Array.isArray(data) || !data.length) { setError('当前浏览器没有旧版文章'); return }
      if (!confirm('将当前浏览器的 ' + data.length + ' 篇旧文章导入知识库？')) return
      for (const d of data) {
        if (typeof d.title !== 'string' || typeof d.category !== 'string' || typeof d.content !== 'string') continue
        await api('/articles', json('POST', { title: d.title, category: d.category, content: d.content }))
      }
      setRefresh(n => n + 1)
      setError('导入完成，请勿重复导入')
    } catch (e) { setError('导入中断，已导入文章会保留。' + (e as Error).message); setRefresh(n => n + 1) }
  }

  if (authLoading) return <div className="auth-screen"><div className="auth-card muted">正在检查登录状态…</div></div>
  if (!user) return <div className="auth-screen"><form className="auth-card" onSubmit={authenticate}>
    <div className="brand auth-brand"><span className="logo">页</span><div>拾页<small>KNOWLEDGE SPACE</small></div></div>
    <div className="auth-copy"><div className="eyebrow">YOUR PRIVATE KNOWLEDGE SPACE</div>
      <h1>{authMode === 'login' ? '欢迎回来。' : '创建你的账户。'}</h1>
      <p>{authMode === 'login' ? '登录后继续整理和保存你的知识。' : '注册后，你的文章将只对你的账户开放。'}</p></div>
    {error && <div className="notice" role="status">{error}<button type="button" onClick={() => setError('')}>关闭</button></div>}
    <label>用户名<input required minLength={3} maxLength={50} autoComplete="username" value={authName}
      onChange={e => setAuthName(e.target.value)} placeholder="3–50 位字母、数字或 . @ + - _" /></label>
    <label>密码<input required minLength={12} maxLength={128} type="password"
      autoComplete={authMode === 'login' ? 'current-password' : 'new-password'} value={authPassword}
      onChange={e => setAuthPassword(e.target.value)} placeholder="至少 12 个字符" /></label>
    <button className="primary auth-submit" disabled={busy}>{busy ? '请稍候…' : authMode === 'login' ? '登录' : '创建账户'}</button>
    <p className="auth-switch">{authMode === 'login' ? '还没有账户？' : '已有账户？'}
      <button type="button" onClick={() => { setAuthMode(authMode === 'login' ? 'register' : 'login'); setError('') }}>
        {authMode === 'login' ? '注册' : '返回登录'}
      </button></p>
  </form></div>

  return <div className="layout">
    <aside>
      <div className="brand"><span className="logo">页</span><div>拾页<small>KNOWLEDGE SPACE</small></div></div>
      <button className="primary new" onClick={() => edit()}>＋ 新建文章</button>
      <div className="label">知识分类</div>
      <nav>{['', ...categories].map(c => <button key={c} className={category === c ? 'active' : ''} onClick={() => {
        setCategory(c); setSelected(null)
      }}>{c || '全部文章'}</button>)}</nav>
      <div className="sidefoot"><span className="account-label">已登录：{user}</span>
        <button onClick={importLocal}>导入本机旧文章</button><button onClick={() => void logout()}>退出登录</button></div>
    </aside>
    <main>
      <header><span>我的空间 / <b>{selected ? selected.title : '知识库'}</b></span>
        <div className="header-right"><time dateTime={clock.toISOString()}>{clock.toLocaleString('zh-CN', { hour12: false })}</time>
          <button className="header-logout" onClick={() => void logout()}>退出</button></div></header>
      {error && <div className="notice" role="status">{error}<button onClick={() => setError('')}>关闭</button></div>}
      {selected ? <article className="reader">
        <div className="actions"><button onClick={() => setSelected(null)}>← 返回列表</button>
          <button onClick={() => edit(selected)}>编辑</button><button onClick={remove}>删除</button></div>
        <span className="tag">{selected.category}</span><h1>{selected.title}</h1>
        <p className="muted">更新于 {new Date(selected.updated_at).toLocaleString('zh-CN')}</p>
        <div className="content">{selected.content}</div>
      </article> : <>
        <section className="intro"><div className="eyebrow">A QUIET PLACE FOR IDEAS</div>
          <h1>把值得记住的，<br/>留在这里。</h1>
          <p>一个简单的知识空间，记录、整理并分享你的想法。</p></section>
        <input className="search" placeholder="搜索文章与想法…" value={query} onChange={e => setQuery(e.target.value)} />
        <div className="section"><h2>{query ? '搜索结果' : category || '最近记录'}</h2><span>{items.length} 篇文章</span></div>
        <div className="cards">{items.map(d => <button className="card" key={d.id} onClick={() => void openArticle(d.id)}>
          <div className="cardmeta"><span className="tag">{d.category}</span><span>{new Date(d.updated_at).toLocaleDateString('zh-CN')}</span></div>
          <h3>{d.title}</h3><p>{d.excerpt}</p>
        </button>)}</div>
        {!items.length && <p className="muted">暂无文章。可以新建文章或调整搜索条件。</p>}
      </>}
    </main>
    {editing && <div className="overlay"><form className="modal" onSubmit={save}>
      <h2>{editing === 'new' ? '写一篇新文章' : '编辑文章'}</h2>
      <label>标题<input required maxLength={120} value={draft.title} onChange={e => setDraft({ ...draft, title: e.target.value })}/></label>
      <label>分类<input required maxLength={40} value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}/></label>
      <label>正文<textarea required maxLength={200000} value={draft.content} onChange={e => setDraft({ ...draft, content: e.target.value })}/></label>
      <div className="actions"><button type="button" onClick={() => setEditing(null)}>取消</button>
        <button className="primary" disabled={busy}>保存文章</button></div>
    </form></div>}
  </div>
}
createRoot(document.getElementById('root')!).render(<App />)

