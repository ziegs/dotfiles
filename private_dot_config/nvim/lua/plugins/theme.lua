-- Auto-sync LazyVim colorscheme with ~/.config/theme/current.json (Rosé Pine Dawn <-> Moon)

local theme_file = vim.fn.expand("~/.config/theme/current.json")

local function read_active_theme()
  local ok, lines = pcall(vim.fn.readfile, theme_file)
  if not ok or not lines or #lines == 0 then
    return "rose-pine-moon", "dark"
  end
  local decoded_ok, data = pcall(vim.json.decode, table.concat(lines, "\n"))
  if not decoded_ok or type(data) ~= "table" then
    return "rose-pine-moon", "dark"
  end
  local name = data.theme or "rose-pine-moon"
  local bg = data.variant == "light" and "light" or "dark"
  return name, bg
end

local function apply_active_theme()
  local name, bg = read_active_theme()
  vim.o.background = bg
  pcall(vim.cmd.colorscheme, name)
end

return {
  {
    "rose-pine/neovim",
    name = "rose-pine",
    lazy = false,
    priority = 1000,
    opts = {
      variant = "auto",
      dark_variant = "moon",
    },
    config = function(_, opts)
      require("rose-pine").setup(opts)
      apply_active_theme()

      -- Live-reload open Neovim instances whenever ~/.config/theme/current.json changes.
      local uv = vim.uv or vim.loop
      local watcher = uv.new_fs_event()
      if watcher and vim.fn.filereadable(theme_file) == 1 then
        watcher:start(
          vim.fn.fnamemodify(theme_file, ":h"),
          {},
          vim.schedule_wrap(function(err, filename)
            if not err and filename == "current.json" then
              apply_active_theme()
            end
          end)
        )
      end
    end,
  },
  {
    "LazyVim/LazyVim",
    opts = {
      colorscheme = function()
        apply_active_theme()
      end,
    },
  },
}
