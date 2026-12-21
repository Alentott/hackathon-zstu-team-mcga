import { useRef } from 'react'
import { useAssemblyMotion } from './useAssemblyMotion'

const ink = '#19232e'
const yellow = '#ffcf00'
const white = '#fffef7'

/** The three planes share the same projection. Draw back-to-front like a paper cutaway. */
export default function Assembly() {
  const svgRef = useRef<SVGSVGElement>(null)
  useAssemblyMotion(svgRef)

  return (
    <svg
      ref={svgRef}
      className="assembly"
      viewBox="0 0 640 510"
      role="img"
      aria-label="教材、课件和习题分层装配示意图"
      stroke={ink}
      strokeWidth="2.2"
      fill="none"
      strokeLinejoin="round"
      strokeLinecap="round"
    >
      <defs>
        <pattern id="hatch" width="5" height="5" patternUnits="userSpaceOnUse">
          <path d="M-1 1 1-1M0 5 5 0M4 6 6 4" strokeWidth=".85"/>
        </pattern>
        <pattern id="pepper" width="5" height="5" patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r=".94" fill={ink} stroke="none"/>
        </pattern>
        <path id="plane" d="m324 27 184 92-243 122-184-92Z"/>
        <path id="leaf" d="m81 149 184 92 243-122v8L265 249 81 157Z"/>
      </defs>
      <g strokeWidth="1.15" opacity=".7" strokeDasharray="6 6">
        <path d="M81 101V403M265 199V486M508 88V370M324 7V262"/>
        <path d="m34 329 287 144m-93 8 319-160M38 170 356 11m-82-9 263 132"/>
      </g>
      <g strokeWidth="1">
        {[ [81,98],[324,16],[508,367],[265,482],[521,128],[52,245],[380,438] ].map(([x,y])=>
          <path key={x} transform={`translate(${x} ${y})`} d="M-5 0H5M0-5V5"/>)}
      </g>
      <use href="#plane" fill="url(#hatch)" strokeWidth="1" transform="translate(13 239)"/>

      {/* Exercises layer - fixed baseline */}
      <g transform="translate(0 215)" data-layer="exercises">
        <use href="#leaf" y="7" fill={ink}/>
        <use href="#leaf" fill={white}/>
        <use href="#plane" fill={white}/>
        <path d="m82 153 183 92 243-122M265 241v13" strokeWidth="1"/>
        <g transform="matrix(.92 .46 -1 .502 324 27)" strokeLinecap="square">
          <path d="M15 16H185V227H15Z" strokeWidth="1"/>
          {[80,119,158,197].map((y,i)=><g key={y} transform={`translate(30 ${y})`}>
            <rect width="17" height="17" fill={i===3?white:yellow}/>
            {i<3 && <path d="m3 7 6 7L23-6" strokeWidth="4"/>}
            <path d="M33 3h98" strokeWidth="4"/>
            <path d="M33 14h67" strokeWidth="2"/>
          </g>)}
          <path d="M153 120h19m-19 4h19m-19 4h19" strokeWidth="1"/>
        </g>
      </g>

      {/* Gap line between exercises and slides */}
      <path data-layer="lower-gap" d="M81 268V364M265 360v96M508 238v96" strokeDasharray="5 6" strokeWidth="1.2"/>

      {/* Slides layer wrapper for animation */}
      <g data-layer="slides-wrapper">
        <g transform="translate(0 119)">
          <use href="#leaf" fill={white}/>
          <use href="#leaf" fill="url(#hatch)" strokeWidth="1"/>
          <use href="#plane" fill={white}/>
          <g transform="matrix(.92 .46 -1 .502 324 27)">
            <rect x="13" y="13" width="174" height="218" rx="3" strokeWidth="1.5"/>
            <path d="M13 211h174M25 193V98H94v95Z" strokeWidth="1.6"/>
            <path d="M33 181h12v-27H33Zm20 0h12v-48H53Zm20 0h12v-66H73Z" fill={yellow}/>
            <path d="M110 123h59m-59 16h40m-40 16h59m-59 16h50m-50 16h28" strokeWidth="4"/>
            <path d="M26 221h25m105 0h15" strokeWidth="3"/>
          </g>
        </g>
      </g>

      {/* Gap line between slides and textbook */}
      <g data-layer="gap-lines">
        <path d="M81 149V268M265 241v119M508 119v119" strokeDasharray="5 6" strokeWidth="1.2"/>
      </g>

      {/* Textbook layer wrapper for animation */}
      <g data-layer="textbook-wrapper">
        <g>
          <use href="#leaf" y="33" fill={ink}/>
          <use href="#plane" y="33" fill={yellow}/>
          <path d="m86 149 179 89 238-119v34L265 272 86 182Z" fill="#fff9e6"/>
          <g strokeWidth=".95">
            <path d="m93 164 172 86 238-119M108 177l157 79 216-108M91 176l174 87 238-119m-238 97v30"/>
            <path d="m320 238 120-60m-312 9 76 38m177-32 90-45"/>
          </g>
          <path d="m393 190 29-15v42l-14-3-15 18Z" fill={yellow}/>
          <path d="M81 149v32q0 8 8 12l14 7v-40Z" fill={ink}/>
          <use href="#leaf" fill={yellow}/>
          <use href="#plane" fill={yellow} strokeWidth="2.7"/>
          <path d="m81 149 243-122 15 7.5-243 122v8L81 157Z" fill={ink}/>
          <path d="M104 160 347 38" strokeWidth="1.3"/>
          <g transform="matrix(.92 .46 -1 .502 324 27)" stroke={ink}>
            <path d="M35 16h148v211H35Z" strokeWidth="1.3"/>
            <path d="M47 28h65m-65 8h32M48 205h50m-50 8h32" strokeWidth="3"/>
            <path d="M108 92c-12-10-30-12-47-9v60c16-3 34 0 47 10 13-10 31-13 47-10V83c-17-3-35-1-47 9Z" strokeWidth="6"/>
            <path d="M108 93v56m-37-53q15-1 27 5m-27 7q15-1 27 5m-27 7q15-1 27 5" strokeWidth="4"/>
            <path d="m119 112 7 8 18-22" strokeWidth="6"/>
            {Array.from({length:12},(_,i)=><path key={i} d={`M${131+i*3.4} 196v18`} strokeWidth={i%3===0?3:1}/>)}
          </g>
          <path d="M93 171v15" stroke={yellow} strokeWidth="3"/>
        </g>
      </g>

      {/* Pencil - stays in place */}
      <g transform="translate(39 386) rotate(26.5)">
        <path d="M8 12H175l28 9-28 8H8Z" fill="url(#pepper)" stroke="none"/>
        <rect width="172" height="19" rx="3" fill={yellow}/>
        <path d="M172 0l29 9-29 10-4-5 4-4-4-5Z" fill={white}/>
        <path d="m190 6 11 3-11 4Z" fill={ink}/>
        <path d="M21 0h14v19H21Z" fill={white}/>
        <path d="M2 3h17v13H2Z" fill={ink}/>
        <path d="M35 5h133M35 14h133M26 0v19" strokeWidth="1.2"/>
      </g>

      {/* Annotations wrapper for animation */}
      <g data-layer="annotations">
        {[[441,112,511,62,'教材'],[428,250,525,205,'课件'],[425,363,535,329,'习题']].map(([x,y,b,c,title],i)=>
          <g key={title} strokeWidth="1.6">
            <path d={`M${x} ${y} ${b} ${c}H620`}/>
            <circle cx={x} cy={y} r="4.5" fill={ink} stroke={white} strokeWidth="1.3"/>
            <g transform={`translate(534 ${Number(c)-10})`} stroke="none" fill={ink}>
              <text fontFamily="var(--mono)" fontSize="14" fontWeight="600">0{i+1}</text>
              <text x="29" fontSize="19" letterSpacing="2" fontWeight="700">{title}</text>
            </g>
          </g>)}
      </g>

      {/* Hit area for hover detection */}
      <rect
        stroke="none"
        x={65}
        y={20}
        width={455}
        height={458}
        fill="transparent"
        pointerEvents="all"
        data-hit-area="true"
      />
    </svg>
  )
}
