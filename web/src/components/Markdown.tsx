import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

/**
 * Model output as markdown. Raw HTML is never rendered, links open in a new tab only when they are http or https,
 * and images are dropped, since an image address in model output would send a request when the page is read.
 */
export function Markdown({
  children,
  lineClass,
}: {
  children: string
  /** Extra classes for the list item or table row that starts on a source line (1-based), used to mark changes. */
  lineClass?: (line: number) => string | undefined
}) {
  return (
    <div className="flex flex-col gap-2 break-words [&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_h1]:text-base [&_h1]:font-semibold [&_h2]:text-sm [&_h2]:font-semibold [&_h3]:font-semibold [&_ol]:list-decimal [&_ol]:pl-5 [&_pre]:overflow-auto [&_pre]:rounded-md [&_pre]:border [&_pre]:border-border [&_pre]:bg-background [&_pre]:p-3 [&_ul]:list-disc [&_ul]:pl-5 [&_td]:border [&_td]:border-border [&_td]:px-2 [&_td]:py-1 [&_td]:align-top [&_th]:border [&_th]:border-border [&_th]:bg-muted [&_th]:px-2 [&_th]:py-1 [&_th]:text-left">
      <ReactMarkdown
        disallowedElements={['img']}
        skipHtml
        remarkPlugins={[remarkGfm]}
        components={{
          // Wide tables scroll inside the panel instead of stretching the page.
          table: ({ children: rows }) => (
            <div className="max-w-full overflow-x-auto">
              <table className="border-collapse text-sm">{rows}</table>
            </div>
          ),
          li: ({ node, children: item }) => (
            <li className={lineClass?.(node?.position?.start.line ?? 0)}>{item}</li>
          ),
          tr: ({ node, children: cells }) => (
            <tr className={lineClass?.(node?.position?.start.line ?? 0)}>{cells}</tr>
          ),
          a: ({ href, children: label }) =>
            href === '#changed' ? (
              <ins className="underline decoration-s-wait decoration-2 underline-offset-2">
                {label}
              </ins>
            ) : href && /^https?:\/\//i.test(href) ? (
              <a href={href} target="_blank" rel="noreferrer" className="text-primary underline">
                {label}
              </a>
            ) : (
              <span>{label}</span>
            ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
}
