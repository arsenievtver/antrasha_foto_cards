import { useNavigate } from "react-router-dom";
import "./HomeBottomBar.css";

export default function HomeBottomBar({ onAboutClick }) {
	const navigate = useNavigate();
	return (
		<div className="hv2-bottom">
			<button
				type="button"
				className="hv2-bottom__about"
				onClick={() => navigate("/mine")}
			>
				Моё
			</button>
			<button type="button" className="hv2-bottom__about" onClick={onAboutClick}>
				О бутике
			</button>
		</div>
	);
}
