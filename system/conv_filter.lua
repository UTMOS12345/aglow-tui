-- Aglow note converter: Obsidian-only syntax -> LaTeX (used by conv_export.py with conv_template.tex).
-- conv_export.py replaced maths, links, pictures, tags, HTML... by tokens (U+E000 id U+E001); their meaning is in
-- store.json next to the note. This filter puts the LaTeX back and draws callouts, tables, code and figures.
-- Only this file and the template write LaTeX commands: text of the note always goes through pandoc's escaping.

local T0, T1 = "\u{e000}", "\u{e001}"
local TOKEN = T0 .. "(%w+)" .. T1
local TEXTWIDTH = 455          -- pt, A4 with 25 mm margins (a book has narrower columns: fields.width)
local book, spots = false, {}  -- a whole notebook in one file; spots: the places of ideas that a link can jump to
local store, notes, note_count = {}, {}, 0
local open_boxes = false        -- true: no boxes at all (conv_export.py asks for it when a box breaks the build)

local function rawi(s) return pandoc.RawInline("latex", s) end
local function rawb(s) return pandoc.RawBlock("latex", s) end
local function is_marker(x) return type(x) == "table" and x.tok ~= nil end
local function plain(s) return (s:gsub(TOKEN, function(id) return store[id] and store[id].raw or "" end)) end

local function add(list, more)
  for _, x in ipairs(more) do list[#list + 1] = x end
  return list
end

local WRITER = pandoc.WriterOptions { wrap_text = "none" }
local function to_latex(inlines)
  local s = pandoc.write(pandoc.Pandoc { pandoc.Plain(inlines) }, "latex", WRITER)
  return (s:gsub("%s+$", ""))
end

-- ---------- inline text ----------

local blocks, inlines, flat, decorate              -- defined below

local CONTAINERS = { Emph = true, Strong = true, Strikeout = true, Superscript = true, Subscript = true,
                     SmallCaps = true, Underline = true, Quoted = true, Span = true }

-- \mhl, \munder and \mstrike go through their text word by word, so formulas are boxed, long bold parts are cut
-- into words, and a line break ends one group and starts the next.
function decorate(command, items)
  local out = { rawi(command .. "{") }
  for _, x in ipairs(items) do
    local math = x.t == "RawInline" and x.text:match("^\\%((.*)\\%)$")
    if math then out[#out + 1] = rawi("\\mbox{$" .. math .. "$}")
    elseif x.t == "LineBreak" then add(out, { rawi("}"), x, rawi(command .. "{") })
    elseif (x.t == "Strong" or x.t == "Emph") and #x.content > 1 then
      local word = {}
      for _, y in ipairs(x.content) do
        if y.t == "Space" then
          if #word > 0 then out[#out + 1] = pandoc[x.t](word); word = {} end
          out[#out + 1] = y
        else word[#word + 1] = y end
      end
      if #word > 0 then out[#out + 1] = pandoc[x.t](word) end
    else out[#out + 1] = x end
  end
  out[#out + 1] = rawi("}")
  return out
end

-- Text and tokens as a flat list; tokens become tables { tok = ..., id = ... }.
local function expand(list, out)
  out = out or {}
  for _, x in ipairs(list) do
    if x.t == "Str" then
      local pos = 1
      while true do
        local a, b, id = x.text:find(TOKEN, pos)
        if not a then break end
        if a > pos then out[#out + 1] = pandoc.Str(x.text:sub(pos, a - 1)) end
        if store[id] then out[#out + 1] = { tok = store[id], id = id } end
        pos = b + 1
      end
      if pos <= #x.text then out[#out + 1] = pandoc.Str(x.text:sub(pos)) end
    elseif x.t == "SoftBreak" then
      out[#out + 1] = pandoc.LineBreak()           -- Obsidian shows single newlines
    elseif CONTAINERS[x.t] then
      x.content = flat(inlines(x.content))
      if x.t == "Strikeout" then
        add(out, decorate("\\mstrike", x.content))
      elseif x.t == "Span" then
        add(out, x.content)
      else
        out[#out + 1] = x
      end
    else
      out[#out + 1] = x
    end
  end
  return out
end

-- Long names in code need places where the line may break.
local function code(text)
  text = plain(text)
  if not text:find("%S%S%S%S%S%S%S%S%S%S%S%S%S%S%S%S%S%S%S%S") then return { pandoc.Code(text) } end
  local out, cur = {}, ""
  for ch in text:gmatch(utf8.charpattern) do
    cur = cur .. ch
    if ch:find("[/%._,=&%?%-%(:]") and #cur > 3 then
      out[#out + 1] = pandoc.Code(cur); out[#out + 1] = rawi("\\allowbreak{}"); cur = ""
    end
  end
  if cur ~= "" then out[#out + 1] = pandoc.Code(cur) end
  return out
end

-- some_long_file_name in running text can break after _ and /
local function long_word(x)
  if #x.text < 16 or not x.text:find("[_/]") or x.text:find("^https?:") then return { x } end
  local out = {}
  for part, sep in x.text:gmatch("([^_/]*)([_/]*)") do
    if part .. sep ~= "" then
      if #out > 0 then out[#out + 1] = rawi("\\allowbreak{}") end
      out[#out + 1] = pandoc.Str(part .. sep)
    end
  end
  return out
end

local function footnote(x)
  local key = pandoc.utils.stringify(pandoc.Pandoc(x.content))
  if book and key:find("Step check: follows") then return rawi("\\steptick{}") end      -- needs no source
  local tick = key:find("^✅") or key:find("okmark")
  for id in key:gmatch(TOKEN) do tick = tick or store[id] and store[id].raw == "✅" end
  local sign = tick and "\\notetick{" or "\\notemark{"
  for _, n in ipairs(notes) do if n.key == key then return rawi(sign .. n.number .. "}") end end
  note_count = note_count + 1
  local n = { key = key, number = note_count }
  notes[#notes + 1] = n
  n.blocks = blocks(x.content, { width = TEXTWIDTH - 20, nested = true })
  return rawi(sign .. n.number .. "}")
end
local function is_mark(x) return x and x.t == "RawInline" and (x.text:find("^\\note[mt][ai][rc]k{") or x.text == "\\steptick{}") end

local function link(x)
  local target = plain(x.target)
  local content = flat(inlines(x.content))
  if target:find("^https?://") or target:find("^mailto:") then
    if book and pandoc.utils.stringify(pandoc.Inlines(content)):gsub("%s", "") == target then   -- a bare address: the site is enough
      return { pandoc.Link({ pandoc.Str((target:gsub("^https?://", ""):gsub("^www%.", ""):gsub("/.*$", ""))) }, target) }
    end
    return { pandoc.Link(content, target) }
  end
  return { pandoc.Emph(content) }                  -- files on this computer: a link would be dead and shows the path
end

local function wrap(name, items)
  items = flat(items)
  if name == "b" then return pandoc.Strong(items) end
  if name == "i" or name == "link" then return pandoc.Emph(items) end
  if name == "sub" then return pandoc.Subscript(items) end
  if name == "sup" then return pandoc.Superscript(items) end
  if name == "kbd" or name == "small" then
    return add(add({ rawi(name == "kbd" and "\\texttt{" or "{\\small ") }, items), { rawi("}") })
  end
  return decorate(({ mark = "\\mhl", u = "\\munder", s = "\\mstrike" })[name], items)
end

-- Pairs opening and closing tokens and replaces the others. The result may still hold markers for
-- things that need a line of their own: { special = "image" | "display" | "badmath" }.
function inlines(list)
  local stack = { { items = {} } }
  local function put(x) local top = stack[#stack].items; top[#top + 1] = x end
  local function drop_level()                      -- an opening token without its closing one
    local lost = table.remove(stack)
    add(stack[#stack].items, lost.items)
  end
  for _, x in ipairs(expand(list)) do
    if not is_marker(x) then
      if x.t == "Code" then add(stack[#stack].items, code(x.text))
      elseif x.t == "Link" then add(stack[#stack].items, link(x))
      elseif x.t == "Note" then
        local top = stack[#stack].items
        local mark, last = footnote(x), top[#top]
        if is_mark(last) then                      -- "1,2", not "12"
          if last.text ~= mark.text then put(rawi("\\textsuperscript{,}")); put(mark) end
        else put(mark) end
      elseif x.t == "RawInline" and x.format ~= "latex" then put(pandoc.Str(plain(x.text)))
      elseif x.t == "Image" then put(pandoc.Str("[" .. plain(x.src) .. "]"))
      elseif x.t == "Str" then add(stack[#stack].items, long_word(x))
      else put(x) end
    else
      local tok, k = x.tok, x.tok.k
      if k == "o" then stack[#stack + 1] = { name = tok.n, to = tok.t, items = {} }
      elseif k == "c" then
        local at
        for i = #stack, 2, -1 do if stack[i].name == tok.n then at = i; break end end
        if at then
          while #stack > at do drop_level() end
          local done = table.remove(stack)
          if tok.n == "cap" then
            local top = stack[#stack].items
            local pic = top[#top]
            if type(pic) == "table" and pic.special == "image" then pic.caption = flat(done.items)
            else add(top, done.items) end
          else
            local w = tok.n == "jump" and add(add({ rawi("\\jump{" .. done.to .. "}{") }, flat(done.items)), { rawi("}") })
              or wrap(tok.n, done.items)
            if type(w) == "table" and w.t == nil then add(stack[#stack].items, w) else put(w) end
          end
        end
      elseif k == "m" then
        if tok.bad and tok.d then put({ special = "badmath", tok = tok })
        elseif tok.bad then add(stack[#stack].items, code(tok.raw))
        elseif tok.d then put({ special = "display", tok = tok })
        else put(rawi("\\(" .. tok.t .. "\\)")) end
      elseif k == "br" then put(pandoc.LineBreak())
      elseif k == "t" then put(rawi("\\notetag{")); put(pandoc.Str(tok.t)); put(rawi("}"))
      elseif k == "e" then
        put(pandoc.Str(tok.file and "(file: " or "(see the note "))
        put(pandoc.Emph { pandoc.Str(tok.t) }); put(pandoc.Str(")"))
      elseif k == "i" and tok.file and tok.w and tok.w > 0 and tok.w <= 64 then
        put(rawi("\\inlinepicture[width=" .. string.format("%.0f", tok.w * 0.75) .. "pt]{" .. tok.file .. "}"))
      elseif k == "i" then put({ special = "image", tok = tok })
      elseif k == "co" then put(pandoc.Str(tok.raw)) end
    end
  end
  while #stack > 1 do drop_level() end
  return stack[1].items
end

local function picture_options(tok)
  if tok.w and tok.w > 0 then return "[width=" .. string.format("%.0f", tok.w * 0.75) .. "pt]" end
  if tok.px and tok.px > 0 and tok.px < 560 then return "[width=" .. string.format("%.0f", tok.px * 0.75) .. "pt]" end
  return ""
end

-- Where nothing can stand on its own line (titles, table cells, inside bold): everything inline.
function flat(items)
  local out = {}
  for _, x in ipairs(items) do
    if type(x) == "table" and x.special then
      if x.special == "display" then out[#out + 1] = rawi("\\(\\displaystyle " .. x.tok.t .. "\\)")
      elseif x.special == "badmath" then add(out, code(x.tok.raw))
      elseif x.tok.file then
        out[#out + 1] = rawi("\\inlinepicture" .. picture_options(x.tok) .. "{" .. x.tok.file .. "}")
      else
        out[#out + 1] = rawi("\\missingpicture{" .. to_latex { pandoc.Str(x.tok.name) } .. "}")
      end
    else
      out[#out + 1] = x
    end
  end
  return out
end

local function is_space(x)
  return x ~= nil and type(x) ~= "table" and (x.t == "Space" or x.t == "LineBreak" or x.t == "SoftBreak")
end
local function is_display(x) return type(x) == "table" and x.special == "display" end

-- Line breaks and spaces at the ends of a paragraph and next to a display formula are dropped.
local function tidy(items)
  local out = {}
  for i, x in ipairs(items) do
    local skip = false
    if is_space(x) then
      local prev = out[#out]
      local nxt
      for j = i + 1, #items do if not is_space(items[j]) then nxt = items[j]; break end end
      skip = prev == nil or nxt == nil or is_display(prev) or is_display(nxt)
        or (is_space(prev) and not (x.t == "LineBreak" and prev.t == "Space"))
      if not skip and is_space(prev) then out[#out] = nil end
    end
    if not skip then out[#out + 1] = x end
  end
  return out
end

-- ---------- code ----------

local MONO = 0.602 * 0.82                           -- width of one character / font size
local SIZES = { { "\\small", 10 }, { "\\footnotesize", 9 }, { "\\scriptsize", 8 }, { "\\tiny", 6 } }

local function codeblock(text, classes, ctx)
  text = plain(text)
  local longest, drawing = 0, false
  for line in (text .. "\n"):gmatch("(.-)\n") do longest = math.max(longest, utf8.len(line) or #line) end
  for _, c in utf8.codes(text, true) do if c >= 0x2500 and c <= 0x259f then drawing = true; break end end
  local word = 0
  for w in text:gmatch("%S+") do word = math.max(word, utf8.len(w) or #w) end
  local size = SIZES[1][1]
  for i, s in ipairs(SIZES) do                     -- shrink a little to avoid wrapping; diagrams must not wrap at all
    if i > 3 and not drawing then size = SIZES[2][1]; break end
    size = s[1]
    if longest * s[2] * MONO <= ctx.width - 14 then break end
  end
  local out = {}
  if word * 9 * MONO > ctx.width - 60 then classes = {} end    -- only plain code can break inside a long word
  local cb = pandoc.CodeBlock(text, pandoc.Attr("", classes or {}))
  if size ~= SIZES[1][1] then
    return { rawb("{\\codesize{" .. size .. "}"), cb, rawb("}") }
  end
  out[1] = cb
  return out
end

-- ---------- tables ----------

local function chars(s)                             -- length in average letters; symbols and CJK are wider
  local n = 0
  for _, c in utf8.codes(s, true) do n = n + (c >= 0x1100 and c < 0x1e00 and 2 or c >= 0x2190 and 1.9 or c >= 0x400 and c < 0x500 and 1.12 or 1) end
  return n
end

local function math_length(tex)                    -- rough number of characters a formula takes
  local s = tex:gsub("\\[dt]?frac%s*{([^{}]*)}%s*{([^{}]*)}", function(a, b) return #a > #b and a or b end)
  s = s:gsub("\\text[a-z]*", ""):gsub("\\math[a-z]*", ""):gsub("\\left", ""):gsub("\\right", "")
  s = s:gsub("\\qquad", "xxxx"):gsub("\\quad", "xx"):gsub("\\[,;:! ]", ""):gsub("\\%a+", "x")
  s = s:gsub("[{}_^%s]", "")
  return utf8.len(s) or #s
end

-- (length of the longest line, length of the longest piece that can't be broken)
local function measure(items)
  local line, word, best, most, wide = 0, 0, 0, 0, 1
  local function step(n) line = line + n * wide; word = word + n * wide; most = math.max(most, word) end
  local function walk(list)
    for _, x in ipairs(list) do
      if x.t == "Space" or x.t == "SoftBreak" then line = line + 1; word = 0
      elseif x.t == "LineBreak" then best = math.max(best, line); line, word = 0, 0
      elseif x.t == "RawInline" then
        local m = x.text:match("^\\%((.*)\\%)$")
        if m then
          local n = 0
          for part in (m .. "="):gmatch("(.-)[=,]") do       -- TeX can break after = and we allow it after ,
            local k = math_length(part) + 1
            word = n == 0 and word or 0; step(k); n = n + 1
          end
        elseif is_mark(x) then step(1)
        elseif x.text:find("picture") then step(12)
        elseif x.text:find("allowbreak") then word = 0 end
      elseif x.t == "Code" then
        for part, gap in x.text:gmatch("([^ ]*)( ?)") do step((utf8.len(part) or #part) * 1.05); if gap ~= "" then line = line + 1; word = 0 end end
      elseif x.t == "Str" then
        for part in x.text:gmatch("[^%-/]*[%-/]?") do step(chars(part)); if part:find("[%-/]$") then word = 0 end end
      elseif x.content then
        local before = wide
        if x.t == "Strong" then wide = 1.12 end
        walk(x.content)
        wide = before
      end
    end
  end
  walk(items)
  return math.max(best, line), most
end

local function cell_items(cell)
  local items = {}
  for _, b in ipairs(cell.contents or cell) do
    if #items > 0 then items[#items + 1] = pandoc.LineBreak() end
    if b.content then add(items, tidy(flat(inlines(b.content))))
    elseif b.text then items[#items + 1] = pandoc.Code(plain(b.text)) end
  end
  return items
end

local ALIGN = { AlignLeft = "l", AlignRight = "r", AlignCenter = "c", AlignDefault = "l" }
local PALIGN = { l = "\\raggedright", r = "\\raggedleft", c = "\\centering" }

local function render_table(tbl, ctx)
  local rows, header, n = {}, nil, #tbl.colspecs
  local function read(row)
    local r = {}
    for i = 1, n do r[i] = row.cells[i] and cell_items(row.cells[i]) or {} end
    return r
  end
  for _, row in ipairs(tbl.head.rows) do header = read(row) end
  for _, body in ipairs(tbl.bodies) do for _, row in ipairs(body.body) do
    local r = read(row)
    for _, c in ipairs(r) do if #c > 0 then rows[#rows + 1] = r; break end end        -- empty rows are left out
  end end
  if header then
    local empty = true
    for _, c in ipairs(header) do if #c > 0 then empty = false end end
    if empty then header = nil end
  end

  -- column widths, measured in characters
  local want, need, breaks = {}, {}, false
  for i = 1, n do want[i], need[i] = 1, 1 end
  local function look(row, bold)
    for i, c in ipairs(row) do
      local a, b = measure(c)
      want[i] = math.max(want[i], a * bold); need[i] = math.max(need[i], b * bold)
      for _, x in ipairs(c) do if x.t == "LineBreak" then breaks = true end end
    end
  end
  if header then look(header, 1.12) end
  for _, r in ipairs(rows) do look(r, 1) end
  local sum_want, sum_need = 0, 0
  for i = 1, n do
    need[i] = need[i] * 1.06 + 0.4                 -- some letters are wider than the average
    want[i] = math.max(want[i], need[i])
    sum_want = sum_want + want[i]; sum_need = sum_need + need[i]
  end
  local size, unit, sep = "\\small", 4.8, 5       -- unit: average width of a character in pt
  if n > 7 then sep = 4 end
  local room = ctx.width - 2 * sep * (n - 1)
  if sum_need * unit > room or (n > 5 and sum_want * unit > room) then size, unit = "\\footnotesize", 4.3 end
  if sum_need * unit > room then size, unit, sep = "\\scriptsize", 3.8, 3; room = ctx.width - 2 * sep * (n - 1) end

  -- Columns that fit in a fair share of the line get what they want, the others share what is left.
  local fixed = breaks or sum_want * unit > room * 0.97
  local width, open = {}, {}
  for i = 1, n do open[i] = true end
  if sum_need * unit >= room then
    for i = 1, n do width[i] = room * need[i] / sum_need end
  else
    local left, count, again = room, n, true
    while again do
      again = false
      for i = 1, n do
        local w = want[i] * unit * 1.03 + 1
        if open[i] and w <= left / count then
          width[i], open[i], left, count, again = w, false, left - w, count - 1, true
        end
      end
    end
    local needs, wants = 0, 0
    for i = 1, n do if open[i] then needs = needs + need[i] * unit; wants = wants + math.sqrt(want[i]) end end
    for i = 1, n do
      if open[i] then
        width[i] = needs < left and need[i] * unit + (left - needs) * math.sqrt(want[i]) / wants or left * need[i] * unit / needs
      end
    end
  end

  local spec = {}
  for i, cs in ipairs(tbl.colspecs) do
    local al = ALIGN[cs[1]] or "l"
    if fixed then
      spec[i] = string.format(">{%s\\arraybackslash}p{%.3f\\linewidth}", PALIGN[al], width[i] / ctx.width)
    else
      spec[i] = al
    end
  end
  local function line(row, bold)
    local cells = {}
    for i, c in ipairs(row) do
      local items = {}
      for _, x in ipairs(c) do items[#items + 1] = x.t == "LineBreak" and rawi("\\par{}") or x end
      if bold and #items > 0 then items = { pandoc.Strong(items) } end
      cells[i] = to_latex(items)
    end
    return table.concat(cells, " & ") .. " \\\\"
  end
  local colspec = "@{}" .. table.concat(spec) .. "@{}"
  local head = header and (line(header, true) .. "\n\\midrule\n") or ""
  local out = { "{" .. size .. "\\setlength{\\tabcolsep}{" .. sep .. "pt}" }
  local height, tall = 0, {}                       -- lines the table takes; a short one stays on one page
  for _, r in ipairs(rows) do
    local most = 1
    for i, c in ipairs(r) do if fixed then most = math.max(most, math.ceil(measure(c) * unit / width[i])) end end
    height = height + most; tall[#tall + 1] = most
  end
  if not ctx.nested and not book and height > 12 then
    out[#out + 1] = "\\begin{longtable}{" .. colspec .. "}\n\\toprule\n" .. head .. (header and "\\endhead" or "")
    for i, r in ipairs(rows) do out[#out + 1] = line(r) .. (i < #rows and fixed and "\\addlinespace[2pt]" or "") end
    out[#out + 1] = "\\bottomrule\n\\end{longtable}}"
  else                                             -- longtable does not work inside callouts and lists
    local first = 1                                -- long ones are cut, so that a page break fits between
    repeat
      local last, used = first, tall[first] or 1
      while last < #rows and (used + tall[last + 1] <= 24 or height <= 28) do last = last + 1; used = used + tall[last] end
      out[#out + 1] = "\\begin{notetable}\n\\begin{tabular}{" .. colspec .. "}\n\\toprule\n" .. head
      for i = first, math.min(#rows, last) do out[#out + 1] = line(rows[i]) .. (fixed and "\\addlinespace[2pt]" or "") end
      out[#out + 1] = "\\bottomrule\n\\end{tabular}\n\\end{notetable}"
      first = last + 1
    until first > #rows
    out[#out + 1] = "}"
  end
  return rawb(table.concat(out, "\n"))
end

-- ---------- callouts ----------

local STYLE = {
  note = "note", info = "info", todo = "info", abstract = "info", summary = "info", tldr = "info",
  tip = "tip", hint = "tip", important = "important", success = "success", check = "success", done = "success",
  question = "question", help = "question", faq = "question", warning = "warning", caution = "warning",
  attention = "warning", failure = "danger", fail = "danger", missing = "danger", danger = "danger",
  error = "danger", bug = "danger", example = "example", quote = "quote", cite = "quote", details = "details",
}

-- Colours of the template for callouts without a box
local COLOUR = { tip = "tip", example = "example", important = "example", warning = "warning", disputed = "warning",
                 question = "question", gap = "question", success = "success", danger = "danger", info = "info" }

-- Rough number of lines some blocks take. A box inside a box can't be cut at the end of a page.
local function lines(list)
  local n = 0
  for _, b in ipairs(list) do
    if b.t == "CodeBlock" then n = n + 2 + select(2, b.text:gsub("\n", ""))
    elseif b.t == "BulletList" or b.t == "OrderedList" then for _, item in ipairs(b.content) do n = n + lines(item) end
    elseif b.t == "BlockQuote" or b.t == "Div" then n = n + 2 + lines(b.content)
    elseif b.t == "Table" then for _, body in ipairs(b.bodies) do n = n + 3 + 2 * #body.body end
    else
      local text = pandoc.utils.stringify(b)
      for id in text:gmatch(TOKEN) do
        local tok = store[id] or {}
        n = n + (tok.k == "i" and 14 or tok.d and 3 + select(2, tok.raw:gsub("\n", "")) or 0)
      end
      n = n + 1.5 + #text / 80
    end
  end
  return n
end
local function needs_open(body, ctx) return open_boxes or (ctx.boxed and lines(body) > 28) end

-- "Idea 14 – title" in bold, the text goes on in the same line; the place gets a name for the links.
local function run_in(colour, title, body)
  local head = { rawi("\\runin{" .. colour .. "}{") }
  add(head, title); head[#head + 1] = rawi("}")
  local first = body[1]
  if first and (first.t == "Para" or first.t == "Plain") and not (first.content[1] and first.content[1].text and first.content[1].text:find("^\n\\%[")) then
    local rest = { pandoc.Para(add(head, first.content)) }
    for i = 2, #body do rest[#rest + 1] = body[i] end
    return rest
  end
  return add({ pandoc.Para(head) }, body)
end

local function numbered(words)                      -- "Idea 14 – ..." -> "idea-14"
  local k, n = words:match("^(%a+) (%d+)")
  if k == "Idea" or k == "Fact" or k == "Method" then return k:lower() .. "-" .. n end
end

local function spot(name)
  if not name or spots[name] then return {} end
  spots[name] = true
  return { rawi("\\spot{" .. name .. "}") }
end

local function callout(kind, title, body, ctx)
  local words = pandoc.utils.stringify(pandoc.Inlines(title))
  local style = STYLE[kind] or "other"
  if words:find("^Added by AI") then style = "ai"
  elseif words:find("^Gap:") or words == "Gap" then style = "gap"
  elseif words:find("^Disputed") then style = "disputed" end
  if #title == 0 then title = { pandoc.Str((kind:gsub("^%l", string.upper))) } end
  if book then
    local colour = COLOUR[style] or "note"
    local inner = run_in(colour, add(spot(numbered(words)), title), blocks(body, { width = ctx.width - 14, nested = true, boxed = true }))
    if open_boxes then return add({ rawb("\\begin{quote}") }, add(inner, { rawb("\\end{quote}") })) end
    return add({ rawb("\\begin{slimcallout}{" .. style .. "}") }, add(inner, { rawb("\\end{slimcallout}") }))
  end
  local env, open = "callout", needs_open(body, ctx)
  if open then env = "opencallout"; style = COLOUR[style] or "note" end
  local head = { rawi("\\begin{" .. env .. "}{" .. style .. "}{") }
  add(head, title)
  head[#head + 1] = rawi("}")
  local out = { pandoc.Plain(head) }
  if #body == 0 and open then body = { pandoc.Plain { rawi("\\leavevmode") } } end
  add(out, blocks(body, { width = ctx.width - 22, nested = true, boxed = ctx.boxed or not open }))
  out[#out + 1] = rawb("\\end{" .. env .. "}")
  return out
end

-- The first inline of a paragraph if it is a token of this kind: (token, the rest of the paragraph)
local function leading(b, kind)
  if not b or (b.t ~= "Para" and b.t ~= "Plain") then return nil end
  local list = expand(b.content)
  if is_marker(list[1]) and list[1].tok.k == kind then
    local rest = {}
    for i = 2, #list do rest[#rest + 1] = list[i] end
    return list[1].tok, rest
  end
end

-- expand() has already run on these, so it must be possible to run it again on its own result
do
  local first = expand
  expand = function(list, out)
    local todo, res = {}, out or {}
    local function flush() if #todo > 0 then first(todo, res); todo = {} end end
    for _, x in ipairs(list) do
      if is_marker(x) then flush(); res[#res + 1] = x else todo[#todo + 1] = x end
    end
    flush()
    return res
  end
end

-- ---------- blocks ----------

local SEPARATORS = { "·", "•", "|", "/", "–", "—", "-", "←", "→" }
local function only_separators(s)
  for _, c in ipairs(SEPARATORS) do s = s:gsub(c:gsub("%p", "%%%0"), "") end
  return s == ""
end

-- A line with nothing but links (previous | index | next) at the end of a lesson.
local function is_navigation(list)
  local depth, links = 0, 0
  for _, x in ipairs(list) do
    if is_marker(x) then
      if x.tok.n ~= "link" then return false end
      depth = depth + (x.tok.k == "o" and 1 or -1)
      if x.tok.k == "o" then links = links + 1 end
    elseif depth == 0 and not is_space(x) and not (x.t == "Str" and only_separators(x.text)) then
      return false
    end
  end
  return links > 1
end

local function paragraph(b, ctx, out)
  local list = expand(b.content)
  if is_navigation(list) then
    local items = { rawi("\\navline{") }
    add(items, tidy(flat(inlines(list)))); items[#items + 1] = rawi("}")
    out[#out + 1] = pandoc.Para(items)
    return
  end
  local cur = {}
  local make = b.t == "Plain" and pandoc.Plain or pandoc.Para
  local function flush()
    local items = tidy(cur)
    cur = {}
    if #items == 0 then return end
    local only_display = true
    for i = #items, 1, -1 do                       -- the mark of a check stands beside its formula
      if is_display(items[i]) and not items[i].tok.t:find("\\tag") then
        local marks = ""
        local j = i + 1
        while items[j] and (is_space(items[j]) and is_mark(items[j + 1]) or is_mark(items[j]) or items[j].text == "\\textsuperscript{,}") do
          marks = marks .. (items[j].text or ""); table.remove(items, j)
        end
        if marks ~= "" then items[i] = { special = "display", tok = { t = items[i].tok.t, marks = marks } } end
      end
    end
    for i, x in ipairs(items) do
      if is_display(x) then items[i] = rawi("\n\\[\n" .. x.tok.t .. (x.tok.marks and "\n\\tag*{" .. x.tok.marks .. "}" or "") .. "\n\\]\n")
      elseif not is_space(x) then only_display = false end
    end
    local prev = out[#out]
    if only_display and prev and (prev.t == "Para" or prev.t == "Plain") and not prev.content[1].text then
      prev = nil                                   -- starts with a raw command: leave it alone
    end
    if only_display and prev and (prev.t == "Para" or prev.t == "Plain") then
      local joined = add({}, prev.content)         -- a formula belongs to the sentence before it
      out[#out] = (prev.t == "Para" and pandoc.Para or pandoc.Plain)(add(joined, items))
    else
      out[#out + 1] = make(items)
    end
  end
  local all, skip = inlines(list), 0
  for at, x in ipairs(all) do
    if at <= skip then                             -- the caption was taken already
    elseif type(x) == "table" and x.special == "image" then
      flush()
      local under = is_space(all[at + 1]) and all[at + 2]
      if under and under.t == "Emph" and not x.caption and (not all[at + 3] or is_space(all[at + 3]) and type(all[at + 4]) == "table" and all[at + 4].special == "image") then
        x.caption, skip = under.content, at + 2   -- "*words*" in the line under a picture
      end
      local caption = x.caption and #x.caption > 0 and to_latex(x.caption) or ""
      local prev = out[#out]
      if x.tok.file and book and prev and prev.t == "RawBlock" and prev.text:find("^\\notefigure{") then
        out[#out] = rawb("\\figurepair" .. prev.text:sub(12) .. "{" .. x.tok.file .. "}{" .. caption .. "}")
      elseif x.tok.file and book then
        out[#out + 1] = rawb("\\notefigure{" .. x.tok.file .. "}{" .. caption .. "}")
      elseif x.tok.file then
        out[#out + 1] = rawb("\\notefigure" .. picture_options(x.tok) .. "{" .. x.tok.file .. "}{" .. caption .. "}")
      else
        out[#out + 1] = rawb("\\missingfigure{" .. to_latex { pandoc.Str(x.tok.name) } .. "}{" .. caption .. "}")
      end
    elseif type(x) == "table" and x.special == "badmath" then
      flush()
      add(out, codeblock(x.tok.raw, {}, ctx))
    else
      cur[#cur + 1] = x
    end
  end
  flush()
end

local shift, chapter = 0, 0

function blocks(list, ctx)
  local out, i = {}, 1
  while i <= #list do
    local b = list[i]
    local t = b.t
    local opened, title = leading(b, "do")
    if opened then                                 -- <details> ... </details>
      local body, depth, j = {}, 1, i + 1
      while j <= #list do
        if leading(list[j], "do") then depth = depth + 1
        elseif leading(list[j], "dc") then depth = depth - 1 end
        if depth == 0 then break end
        body[#body + 1] = list[j]; j = j + 1
      end
      add(out, callout("details", tidy(flat(inlines(title))), body, ctx))
      i = j
    elseif t == "Para" or t == "Plain" then
      if not leading(b, "dc") then paragraph(b, ctx, out) end
    elseif t == "Header" then
      local text = tidy(flat(inlines(b.content)))
      local name = book and numbered(pandoc.utils.stringify(pandoc.Inlines(text)))
      if #text > 0 and name then                   -- "### Fact 7 – title" looks like an idea in a box
        local para = list[i + 1]
        local body = para and para.t == "Para" and blocks({ para }, ctx) or {}
        if #body > 0 then i = i + 1 end
        out[#out + 1] = rawb("\\par\\addvspace{4pt}\\keepnext{3}")
        add(out, run_in("tip", add(spot(name), text), body))
      elseif #text > 0 then
        if book and b.level == 1 then
          chapter = chapter + 1
          if book.index and chapter == 2 then out[#out + 1] = rawb("\\endgroup") end
          local photos = book.photos_of[chapter] or ""
          local head = add({ rawi("\\spot{note-" .. chapter .. "}") }, text)
          if photos ~= "" then head[#head + 1] = rawi("\\texorpdfstring{\\photosof{" .. photos .. "}}{}") end
          out[#out + 1] = rawb("\\section[" .. to_latex(text) .. "]{" .. to_latex(head) .. "}")
          if book.index and chapter == 1 then out[#out + 1] = rawb("\\begingroup\\indexlist") end
        elseif ctx.nested then out[#out + 1] = pandoc.Para { pandoc.Strong(text) }
        else out[#out + 1] = pandoc.Header(math.max(1, math.min(b.level + shift, 5)), text) end
      end
    elseif t == "BlockQuote" then
      local head, words = leading(b.content[1], "co")
      if head then
        local body = {}
        for j = 2, #b.content do body[#body + 1] = b.content[j] end
        add(out, callout(head.t, tidy(flat(inlines(words))), body, ctx))
      else
        local env = needs_open(b.content, ctx) and "quote" or "notequote"
        out[#out + 1] = rawb("\\begin{" .. env .. "}")
        add(out, blocks(b.content, { width = ctx.width - 20, nested = true, boxed = ctx.boxed or env == "notequote" }))
        out[#out + 1] = rawb("\\end{" .. env .. "}")
      end
    elseif t == "BulletList" or t == "OrderedList" then
      local items = {}
      for k, item in ipairs(b.content) do
        items[k] = blocks(item, { width = ctx.width - 22, nested = true, boxed = ctx.boxed })
      end
      out[#out + 1] = t == "BulletList" and pandoc.BulletList(items) or pandoc.OrderedList(items, b.listAttributes)
    elseif t == "CodeBlock" then
      add(out, codeblock(b.text, b.classes, ctx))
    elseif t == "Table" then
      out[#out + 1] = render_table(b, ctx)
    elseif t == "HorizontalRule" then
      out[#out + 1] = rawb("\\noterule")
    elseif t == "Div" then
      add(out, blocks(b.content, ctx))
    elseif t == "RawBlock" then
      out[#out + 1] = pandoc.Para { pandoc.Str(plain(b.text)) }
    else
      out[#out + 1] = b
    end
    i = i + 1
  end
  return out
end

-- ---------- the whole note ----------

local function heading(b) return b and b.t == "Header" end
local function same(a, b)
  local norm = function(s) return pandoc.text.lower(s):gsub("[%s%p_]+", "") end
  return norm(a) == norm(b)
end

function Pandoc(doc)
  local f = assert(io.open("store.json", "r"))
  local data = pandoc.json.decode(f:read("a"), false)
  f:close()
  store = data.tokens
  local fields = data.fields
  open_boxes = fields.open == true
  if fields.book then book = fields.book; TEXTWIDTH = fields.width end
  local list, title = doc.blocks, { pandoc.Str(fields.title) }

  -- A single H1 at the top is the title; levels start at \section.
  local h1, top = 0, 9
  for _, b in ipairs(list) do if heading(b) and b.level == 1 then h1 = h1 + 1 end end
  if not book and heading(list[1]) and list[1].level == 1
      and (h1 == 1 or same(pandoc.utils.stringify(list[1].content), fields.title)) then
    local words = tidy(flat(inlines(list[1].content)))
    if #words > 0 then title = words end
    list:remove(1)
  end
  for _, b in ipairs(list) do if heading(b) then top = math.min(top, b.level) end end
  shift = 1 - top

  while #list > 0 and list[1].t == "HorizontalRule" do list:remove(1) end
  while #list > 0 and list[#list].t == "HorizontalRule" do list:remove(#list) end
  local out = blocks(list, { width = TEXTWIDTH, nested = false })
  if #notes > 0 then
    if book then out[#out + 1] = rawb("\\section{Sources of the checks}\\sloppy") end
    local row, rest = {}, {}
    for _, n in ipairs(notes) do                   -- in a book the short ones stand in one paragraph
      local only = book and #n.blocks == 1 and (n.blocks[1].t == "Para" or n.blocks[1].t == "Plain") and n.blocks[1].content
      if only then
        while #only > 0 and (only[1].t == "Space" or only[1].t == "RawInline" and only[1].text:find("okmark") or only[1].text == "✅") do only:remove(1) end
        if #row > 0 then row[#row + 1] = rawi("\\quad ") end
        row[#row + 1] = rawi("\\sourceno{" .. n.number .. "}")
        add(row, only)
      else rest[#rest + 1] = n end
    end
    if #row > 0 then add(out, { rawb("{\\footnotesize\\raggedright"), pandoc.Para(row), rawb("\\par}") }) end
    if #rest > 0 then
      out[#out + 1] = rawb("\\begin{notelist}")
      for _, n in ipairs(rest) do
        out[#out + 1] = rawb("\\noteitem{" .. n.number .. "}")
        add(out, n.blocks)
      end
      out[#out + 1] = rawb("\\end{notelist}")
    end
  end

  local meta = { title = pandoc.MetaInlines(title), filetitle = pandoc.MetaInlines { pandoc.Str(fields.title) } }
  if fields.date ~= "" then meta.date = pandoc.MetaInlines { pandoc.Str(fields.date) } end
  if #fields.tags > 0 then
    local tags = {}
    for i, t in ipairs(fields.tags) do
      if i > 1 then tags[#tags + 1] = pandoc.Space() end
      tags[#tags + 1] = pandoc.Str("#" .. t)
    end
    meta.tags = pandoc.MetaInlines(tags)
  end
  if book then
    meta.subtitle = pandoc.MetaInlines { rawi(book.subtitle) }
    local grid = {}
    for i, p in ipairs(book.photos) do
      grid[#grid + 1] = "\\photo{" .. p.file .. "}{" .. string.format("%d", p.n) .. "}{" .. p.of .. "}" .. (i % 3 > 0 and "\\hfill" or "\\par\\vspace{6pt}")
    end
    if #grid > 0 then
      meta.photos = pandoc.MetaBlocks { rawb("\\onecolumn\\section{The original pages}\\noindent\n" .. table.concat(grid, "\n\\noindent\n"):gsub("hfill\n\\noindent", "hfill")) }
    end
  end
  local about = {}
  for i, pair in ipairs(fields.about) do
    about[i] = pandoc.MetaInlines { pandoc.Str(pair[1] .. ": " .. pair[2]) }
  end
  if #about > 0 then meta.about = pandoc.MetaList(about) end
  return pandoc.Pandoc(out, meta)
end
