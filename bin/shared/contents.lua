-- Read the selected TeX inputs, so every link belongs to this volume.
-- No auxiliary-file pass or separate copy of the chapter list is needed.
local M = {}

local function escape(s)
    return (s:gsub("[&%%$#_]", function(c) return "\\" .. c end))
end

function M.read(path)
    local chapters = {}
    local function visit(file)
        local stream = assert(io.open(file), "Missing contents input: " .. file)
        local text = stream:read("*a")
        stream:close()
        text = text:gsub("%%[^\n]*", "")
        for command, argument in text:gmatch("\\(%a+)%s*{([^}]+)}") do
            if command == "Chapter" then
                local division = file:match("tex/([^/]+)/") or ""
                chapters[#chapters + 1] = {ref = argument, division = division}
            elseif command == "input" then
                visit(argument)
            end
        end
    end
    visit(path)

    local divisions, count = {}, 0
    for _, chapter in ipairs(chapters) do
        if not divisions[chapter.division] then
            divisions[chapter.division] = true
            count = count + 1
        end
    end
    local sections, byref = {}, {}
    for index, chapter in ipairs(chapters) do
        chapter.label = chapter.ref == "Prologue" and "Prologue" or "\\ChapterLabel\\ " .. chapter.ref
        if #chapters > 80 then
            -- Use received divisions when they provide a useful contents page;
            -- otherwise give long chapter sequences short local contents lists.
            local key = count >= 4 and chapter.division or math.floor((index - 1) / 20)
            local section = sections[#sections]
            if not section or section.key ~= key then
                section = {key = key, target = "contents." .. chapter.ref, chapters = {}}
                if count >= 4 then
                    section.label = escape(chapter.division:gsub("^%d+%-", ""):gsub("%-", " "):gsub("%f[%a]%l", string.upper))
                end
                sections[#sections + 1] = section
                chapter.section_start = section
            end
            section.chapters[#section.chapters + 1] = chapter
            chapter.parent = section.target
        else
            chapter.parent = "tableofcontents"
        end
        byref[chapter.ref] = chapter
    end
    for _, section in ipairs(sections) do
        section.label = section.label or (section.chapters[1].label .. "--" .. section.chapters[#section.chapters].ref)
    end
    return {chapters = chapters, sections = sections, byref = byref}
end

local function entry(target, label)
    tex.sprint("\\LogosContentsEntry{" .. target .. "}{" .. label .. "}")
end

function M.contents()
    if #M.current.sections > 0 then
        for _, section in ipairs(M.current.sections) do entry(section.target, section.label) end
    else
        for _, chapter in ipairs(M.current.chapters) do entry("chapter." .. chapter.ref, chapter.label) end
    end
end

function M.heading(ref)
    local chapter = assert(M.current.byref[ref], "Chapter absent from selected contents: " .. ref)
    local section = chapter.section_start
    if section then
        tex.sprint("\\LogosSectionHeading{" .. section.target .. "}{" .. section.label .. "}")
        tex.sprint("\\begin{LogosContentsLinks}")
        for _, child in ipairs(section.chapters) do entry("chapter." .. child.ref, child.label) end
        tex.sprint("\\end{LogosContentsLinks}\\clearpage")
    end
    tex.sprint("\\def\\CurrentContentsTarget{" .. chapter.parent .. "}")
    tex.sprint("\\def\\CurrentChapterTitle{" .. chapter.label .. "}")
    tex.sprint("\\def\\CurrentChapterBookmarkLevel{" .. (chapter.parent == "tableofcontents" and "0" or "1") .. "}")
end

return M
